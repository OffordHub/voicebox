import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Drama, Loader2 } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Slider } from '@/components/ui/slider';
import { useToast } from '@/components/ui/use-toast';
import { apiClient } from '@/lib/api/client';
import type { VoiceProfileResponse } from '@/lib/api/types';
import { cn } from '@/lib/utils/cn';

const PRESETS = [
  { key: 'giant', pitch: -5, speed: 0.85 },
  { key: 'elder', pitch: -2, speed: 0.85 },
  { key: 'hero', pitch: -1, speed: 1.0 },
  { key: 'kid', pitch: 4, speed: 1.1 },
  { key: 'elf', pitch: 6, speed: 1.15 },
] as const;

/**
 * "Create a character from this voice": a new Persona with the same samples,
 * plus a pitch and speed offset (the first piece of the Voice Color Mixer).
 */
export function CreateCharacterDialog({
  profile,
  open,
  onOpenChange,
}: {
  profile: VoiceProfileResponse;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [name, setName] = useState('');
  const [pitch, setPitch] = useState(0);
  const [speed, setSpeed] = useState(1);

  useEffect(() => {
    if (open) {
      setName(t('character.defaultName', { name: profile.name }));
      setPitch(0);
      setSpeed(1);
    }
  }, [open, profile.name, t]);

  const create = useMutation({
    mutationFn: () =>
      apiClient.createCharacterVoice(profile.id, {
        name: name.trim(),
        pitch_semitones: pitch,
        speed,
      }),
    onSuccess: (child) => {
      queryClient.invalidateQueries({ queryKey: ['profiles'] });
      toast({ title: t('character.created', { name: child.name, parent: profile.name }) });
      onOpenChange(false);
    },
    onError: (e) =>
      toast({
        title: t('character.failed'),
        description: e instanceof Error ? e.message : String(e),
        variant: 'destructive',
      }),
  });

  const speedLabel =
    Math.abs(speed - 1) < 0.005
      ? t('character.speedNormal')
      : t(speed > 1 ? 'character.faster' : 'character.slower', {
          pct: Math.round(Math.abs(speed - 1) * 100),
        });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="create-character-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Drama className="h-4 w-4 text-accent" />
            {t('character.title', { name: profile.name })}
          </DialogTitle>
          <DialogDescription>
            {t('character.description', { name: profile.name })}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-5">
          <div className="space-y-1.5">
            <label htmlFor="character-name" className="text-sm font-medium">
              {t('character.name')}
            </label>
            <Input id="character-name" value={name} onChange={(e) => setName(e.target.value)} />
          </div>

          <div className="flex flex-wrap gap-2">
            {PRESETS.map((p) => (
              <button
                key={p.key}
                type="button"
                onClick={() => {
                  setPitch(p.pitch);
                  setSpeed(p.speed);
                }}
                className={cn(
                  'rounded-full border px-3 py-1 text-xs hover:bg-accent/10',
                  pitch === p.pitch && speed === p.speed && 'border-accent bg-accent/10',
                )}
              >
                {t(`character.presets.${p.key}`)}
              </button>
            ))}
          </div>

          <div className="space-y-2">
            <div className="flex justify-between text-sm">
              <span className="font-medium">{t('character.pitch')}</span>
              <span className="tabular-nums text-muted-foreground">
                {pitch === 0
                  ? t('character.pitchNormal')
                  : t('character.semitones', { n: pitch > 0 ? `+${pitch}` : pitch })}
              </span>
            </div>
            <Slider
              value={[pitch]}
              onValueChange={([v]) => setPitch(v)}
              min={-8}
              max={8}
              step={0.5}
              aria-label={t('character.pitch')}
            />
            <div className="flex justify-between text-[11px] text-muted-foreground">
              <span>{t('character.deeper')}</span>
              <span>{t('character.higher')}</span>
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex justify-between text-sm">
              <span className="font-medium">{t('character.speed')}</span>
              <span className="tabular-nums text-muted-foreground">{speedLabel}</span>
            </div>
            <Slider
              value={[speed]}
              onValueChange={([v]) => setSpeed(v)}
              min={0.7}
              max={1.4}
              step={0.05}
              aria-label={t('character.speed')}
            />
          </div>

          <p className="text-xs text-muted-foreground">{t('character.hint')}</p>
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button onClick={() => create.mutate()} disabled={!name.trim() || create.isPending}>
            {create.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
            {t('character.create')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
