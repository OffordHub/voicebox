import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Loader2, Pause, Play, Trophy, XCircle } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { useToast } from '@/components/ui/use-toast';
import { apiClient } from '@/lib/api/client';
import type { LikenessCompareJob, LikenessCompareTake, ReferenceMode } from '@/lib/api/types';
import { cn } from '@/lib/utils/cn';

const DEFAULT_TEXT =
  "Hey, it's me. I just wanted to tell you about my day. We went to the park, grabbed some lunch, and honestly, it was one of the best afternoons we've had in a while.";

function scoreColor(score: number | null | undefined) {
  if (score == null) return 'text-muted-foreground';
  if (score >= 85) return 'text-emerald-600';
  if (score >= 65) return 'text-accent';
  if (score >= 40) return 'text-amber-600';
  return 'text-destructive';
}

/**
 * Likeness Lab auto-compare: one sentence, every downloaded voice model, a few
 * takes each; ranked by how much they sound like the Persona.
 */
export function AutoCompareDialog({
  profileId,
  profileName,
  open,
  onOpenChange,
}: {
  profileId: string;
  profileName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [text, setText] = useState(DEFAULT_TEXT);
  const [selected, setSelected] = useState<Set<string> | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [modes, setModes] = useState<Set<ReferenceMode>>(
    new Set<ReferenceMode>(['all', 'focused']),
  );
  const [benchmarkId, setBenchmarkId] = useState<string>('none');
  const [playing, setPlaying] = useState<number | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const { data: models } = useQuery({
    queryKey: ['likeness-models'],
    queryFn: () => apiClient.listLikenessModels(),
    enabled: open,
  });
  const downloaded = (models ?? []).filter((m) => m.downloaded);
  const { data: history } = useQuery({
    queryKey: ['history', 'likeness-benchmarks', profileId],
    queryFn: () => apiClient.listHistory({ profile_id: profileId, limit: 30 }),
    enabled: open,
  });
  const earlierClips = (history?.items ?? []).filter(
    (g) => (g.status ?? 'completed') === 'completed' && !!g.audio_path,
  );
  const chosen = selected ?? new Set(downloaded.map((m) => m.key));

  const { data: job } = useQuery<LikenessCompareJob>({
    queryKey: ['likeness-compare', jobId],
    queryFn: () => apiClient.getLikenessCompare(jobId as string),
    enabled: !!jobId,
    refetchInterval: (q) => (q.state.data?.finished ? false : 2000),
  });

  const start = useMutation({
    mutationFn: () =>
      apiClient.startLikenessCompare(profileId, {
        text,
        models: [...chosen],
        takes_per_model: 1,
        reference_modes: [...modes],
        benchmark_generation_id: benchmarkId === 'none' ? undefined : benchmarkId,
      }),
    onSuccess: (j) => setJobId(j.id),
    onError: (e) =>
      toast({
        title: t('autoCompare.startFailed'),
        description: e instanceof Error ? e.message : String(e),
        variant: 'destructive',
      }),
  });

  const apply = useMutation({
    mutationFn: (index: number) => apiClient.applyLikenessWinner(jobId as string, index),
    onSuccess: (res, index) => {
      const take = job?.takes[index];
      queryClient.invalidateQueries({ queryKey: ['profiles'] });
      toast({
        title: t('autoCompare.applied', {
          model: take?.label ?? res.default_engine,
          name: profileName,
        }),
      });
    },
  });

  function stopAudio() {
    audioRef.current?.pause();
    audioRef.current = null;
    setPlaying(null);
  }

  function togglePlay(take: LikenessCompareTake) {
    if (playing === take.index) {
      stopAudio();
      return;
    }
    stopAudio();
    const audio = new Audio(apiClient.likenessCompareAudioUrl(jobId as string, take.index));
    audio.onended = () => setPlaying(null);
    audioRef.current = audio;
    setPlaying(take.index);
    void audio.play();
  }

  function close() {
    stopAudio();
    if (jobId) void apiClient.deleteLikenessCompare(jobId).catch(() => {});
    setJobId(null);
    setSelected(null);
    onOpenChange(false);
  }

  useEffect(() => () => audioRef.current?.pause(), []);

  const ranked: LikenessCompareTake[] = job
    ? [
        ...job.ranking.map((i) => job.takes[i]),
        ...job.takes.filter((tk) => !job.ranking.includes(tk.index)),
      ]
    : [];
  const bestIndex = ranked.find((tk) => tk.status === 'done' && !tk.is_benchmark)?.index;
  const doneCount =
    job?.takes.filter((tk) => tk.status === 'done' || tk.status === 'failed').length ?? 0;

  return (
    <Dialog open={open} onOpenChange={(o) => (o ? onOpenChange(true) : close())}>
      <DialogContent
        className="sm:max-w-2xl max-h-[90vh] overflow-y-auto"
        data-testid="auto-compare-dialog"
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Trophy className="h-4 w-4 text-accent" />
            {t('autoCompare.title', { name: profileName })}
          </DialogTitle>
          <DialogDescription>{t('autoCompare.description')}</DialogDescription>
        </DialogHeader>

        {!jobId && (
          <div className="space-y-4">
            <div className="space-y-1.5">
              <div className="text-sm font-medium">{t('autoCompare.sentence')}</div>
              <p className="text-xs text-muted-foreground">
                {t('autoCompare.sentenceHint', { name: profileName })}
              </p>
              <Textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                className="min-h-[80px]"
              />
            </div>
            <div className="space-y-1.5">
              <div className="text-sm font-medium">{t('autoCompare.models')}</div>
              <div className="grid grid-cols-2 gap-2">
                {(models ?? []).map((m) => (
                  <label
                    htmlFor={`compare-model-${m.key}`}
                    key={m.key}
                    className={cn(
                      'flex items-center gap-2 rounded-md border px-3 py-2 text-sm',
                      !m.downloaded && 'opacity-50',
                    )}
                  >
                    <Checkbox
                      id={`compare-model-${m.key}`}
                      checked={m.downloaded && chosen.has(m.key)}
                      disabled={!m.downloaded}
                      onCheckedChange={(v) => {
                        const next = new Set(chosen);
                        if (v) next.add(m.key);
                        else next.delete(m.key);
                        setSelected(next);
                      }}
                    />
                    <span className="flex-1">{m.label}</span>
                    {!m.downloaded && (
                      <span className="text-xs text-muted-foreground">
                        {t('autoCompare.notDownloaded')}
                      </span>
                    )}
                  </label>
                ))}
              </div>
              <p className="text-xs text-muted-foreground">{t('autoCompare.modelsHint')}</p>
            </div>
            <div className="space-y-1.5">
              <div className="text-sm font-medium">{t('autoCompare.referenceTitle')}</div>
              <div className="flex flex-wrap gap-2">
                {(['all', 'extended', 'focused'] as const).map((m) => (
                  <label
                    key={m}
                    htmlFor={`compare-mode-${m}`}
                    className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
                  >
                    <Checkbox
                      id={`compare-mode-${m}`}
                      checked={modes.has(m)}
                      onCheckedChange={(v) => {
                        const next = new Set(modes);
                        if (v) next.add(m);
                        else next.delete(m);
                        setModes(next);
                      }}
                    />
                    {t(`voiceTuning.reference.${m}`)}
                  </label>
                ))}
              </div>
              <p className="text-xs text-muted-foreground">{t('autoCompare.referenceHint')}</p>
            </div>
            <div className="space-y-1.5">
              <div className="text-sm font-medium">{t('autoCompare.benchmarkTitle')}</div>
              <Select value={benchmarkId} onValueChange={setBenchmarkId}>
                <SelectTrigger data-testid="benchmark-select">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">{t('autoCompare.benchmarkNone')}</SelectItem>
                  {earlierClips.map((g) => (
                    <SelectItem key={g.id} value={g.id}>
                      {new Date(g.created_at).toLocaleDateString()} · {g.text.slice(0, 50)}
                      {g.text.length > 50 ? '…' : ''}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">{t('autoCompare.benchmarkHint')}</p>
            </div>
          </div>
        )}

        {jobId && job && (
          <div className="space-y-2" data-testid="auto-compare-results">
            {!job.finished && (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                {t('autoCompare.progress', { done: doneCount, total: job.takes.length })}
              </div>
            )}
            {ranked.map((take) => {
              const isBest = job.finished && take.index === bestIndex;
              return (
                <div
                  key={take.index}
                  className={cn(
                    'flex items-start gap-3 rounded-lg border p-3',
                    isBest && 'border-emerald-500/60 bg-emerald-500/5',
                    take.is_benchmark && 'border-dashed border-accent/60 bg-accent/5',
                  )}
                  data-testid="auto-compare-take"
                >
                  <div className="w-10 shrink-0 text-center">
                    {take.status === 'done' ? (
                      <span
                        className={cn('text-lg font-semibold tabular-nums', scoreColor(take.score))}
                      >
                        {take.score ?? '—'}
                        {take.score != null && <span className="text-xs">%</span>}
                      </span>
                    ) : take.status === 'failed' ? (
                      <XCircle className="h-5 w-5 text-destructive mx-auto" />
                    ) : (
                      <Loader2 className="h-5 w-5 animate-spin text-muted-foreground mx-auto" />
                    )}
                  </div>
                  <div className="flex-1 min-w-0 space-y-0.5">
                    <div className="text-sm font-medium flex items-center gap-1.5">
                      {isBest && <Trophy className="h-3.5 w-3.5 text-emerald-600" />}
                      {take.is_benchmark ? t('autoCompare.benchmarkLabel') : take.label}
                      {!take.is_benchmark && take.reference_mode && (
                        <span className="text-[10px] rounded-full border px-1.5 py-0.5 font-normal text-muted-foreground">
                          {t(`voiceTuning.referenceShort.${take.reference_mode}`)}
                        </span>
                      )}
                    </div>
                    {take.status === 'failed' && (
                      <p className="text-xs text-destructive line-clamp-2">{take.error}</p>
                    )}
                    {take.status === 'done' &&
                      (take.noticeable.length > 0 ? (
                        take.noticeable.map((n) => (
                          <p key={n} className="text-xs text-muted-foreground">
                            ⚠️ {n}
                          </p>
                        ))
                      ) : (
                        <p className="text-xs text-muted-foreground">
                          ✓ {t('autoCompare.noDifferences')}
                        </p>
                      ))}
                  </div>
                  {take.status === 'done' && (
                    <div className="flex items-center gap-1.5 shrink-0">
                      <Button
                        type="button"
                        size="icon"
                        variant="outline"
                        className="h-8 w-8"
                        onClick={() => togglePlay(take)}
                        aria-label={t('autoCompare.play')}
                      >
                        {playing === take.index ? (
                          <Pause className="h-3.5 w-3.5" />
                        ) : (
                          <Play className="h-3.5 w-3.5" />
                        )}
                      </Button>
                      {!take.is_benchmark && (
                        <Button
                          type="button"
                          size="sm"
                          variant={isBest ? 'default' : 'outline'}
                          onClick={() => apply.mutate(take.index)}
                          disabled={apply.isPending}
                        >
                          <CheckCircle2 className="h-3.5 w-3.5 mr-1" />
                          {t('autoCompare.useThis')}
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
            {job.finished && job.corrections && Object.keys(job.corrections).length > 0 && (
              <div
                className="rounded-lg border p-3 text-xs space-y-1"
                data-testid="auto-compare-corrections"
              >
                <p className="font-medium text-sm">{t('autoCompare.correctionsTitle')}</p>
                {Object.entries(job.corrections).map(([engine, corr]) => (
                  <p key={engine} className="text-muted-foreground">
                    <span className="text-foreground">
                      {job.takes.find((tk) => tk.engine === engine)?.label ?? engine}:
                    </span>{' '}
                    {corr.summary}
                  </p>
                ))}
                <p className="text-muted-foreground pt-1">{t('autoCompare.correctionsHint')}</p>
              </div>
            )}
            {job.finished && (
              <p className="text-xs text-muted-foreground pt-1">{t('autoCompare.listenHint')}</p>
            )}
          </div>
        )}

        <DialogFooter>
          {!jobId ? (
            <>
              <Button variant="ghost" onClick={close}>
                {t('common.cancel')}
              </Button>
              <Button
                onClick={() => start.mutate()}
                disabled={start.isPending || chosen.size === 0 || modes.size === 0 || !text.trim()}
              >
                {start.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
                {t('autoCompare.run', {
                  count: chosen.size * modes.size + (benchmarkId === 'none' ? 0 : 1),
                })}
              </Button>
            </>
          ) : (
            <Button variant="outline" onClick={close}>
              {job?.finished ? t('autoCompare.done') : t('autoCompare.stop')}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
