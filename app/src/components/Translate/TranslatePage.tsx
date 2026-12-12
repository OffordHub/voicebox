import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Download,
  FileAudio,
  Languages,
  Loader2,
  Pause,
  Play,
  Trash2,
  Upload,
  Users,
  Wand2,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Progress } from '@/components/ui/progress';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Slider } from '@/components/ui/slider';
import { Textarea } from '@/components/ui/textarea';
import { useToast } from '@/components/ui/use-toast';
import { apiClient } from '@/lib/api/client';
import type { DubJob, DubSegment } from '@/lib/api/types';
import { useProfiles } from '@/lib/hooks/useProfiles';
import { cn } from '@/lib/utils/cn';

const AUTO = '__auto__';
const PERSONA_MODEL = '__persona__';
const ENGINE_LABELS: Record<string, string> = {
  chatterbox: 'Chatterbox (23 languages)',
  qwen: 'Qwen3-TTS (10 languages)',
  omnivoice: 'OmniVoice (many languages)',
};

function fmt(t: number) {
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

const STATUS_LABEL: Record<DubJob['status'], string> = {
  analyzing: 'Analyzing',
  review: 'Ready to review',
  synthesizing: 'Voicing',
  done: 'Done',
  failed: 'Failed',
};

/** Translate / Dub: re-voice a video or recording in another language. */
export function TranslatePage() {
  const [selected, setSelected] = useState<string | null>(null);
  const { data: dubs = [] } = useQuery({
    queryKey: ['dubs'],
    queryFn: () => apiClient.listDubs(),
    refetchInterval: (q) =>
      (q.state.data ?? []).some((d) => d.status === 'analyzing' || d.status === 'synthesizing')
        ? 2000
        : false,
  });

  useEffect(() => {
    if (!selected && dubs.length) setSelected(dubs[0].id);
  }, [dubs, selected]);

  return (
    <div className="flex flex-col h-full min-h-0 overflow-y-auto w-full max-w-5xl gap-6 pb-10 pr-2">
      <header>
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <Languages className="h-6 w-6 text-accent" /> Translate
        </h1>
        <p className="text-sm text-muted-foreground mt-1">
          Re-voice a video or recording in another language, spoken by your Personas. Each speaker
          keeps their own voice, every line stays in time, and you can review the translation before
          anything is spoken.
        </p>
      </header>

      <NewDubCard onCreated={setSelected} />

      {dubs.length > 0 && (
        <div className="flex flex-wrap gap-2" data-testid="dub-list">
          {dubs.map((d) => (
            <button
              type="button"
              key={d.id}
              onClick={() => setSelected(d.id)}
              className={cn(
                'rounded-full border px-3 py-1.5 text-xs flex items-center gap-2 transition-colors',
                selected === d.id
                  ? 'border-accent bg-accent/10'
                  : 'border-border hover:bg-muted/50',
              )}
            >
              <FileAudio className="h-3.5 w-3.5" />
              <span className="max-w-[14rem] truncate">{d.filename}</span>
              <span className="text-muted-foreground">
                → {d.target_language.toUpperCase()} · {STATUS_LABEL[d.status]}
              </span>
            </button>
          ))}
        </div>
      )}

      {selected && <DubView id={selected} onDeleted={() => setSelected(null)} />}
    </div>
  );
}

function useLanguages() {
  return useQuery({
    queryKey: ['dub-languages'],
    queryFn: () => apiClient.getDubLanguages(),
    staleTime: Infinity,
  });
}

function NewDubCard({ onCreated }: { onCreated: (id: string) => void }) {
  const { toast } = useToast();
  const qc = useQueryClient();
  const { data: langs } = useLanguages();
  const [file, setFile] = useState<File | null>(null);
  const [source, setSource] = useState(AUTO);
  const [target, setTarget] = useState('es');
  const inputRef = useRef<HTMLInputElement>(null);

  const create = useMutation({
    mutationFn: () =>
      apiClient.createDub(file as File, target, source === AUTO ? undefined : source),
    onSuccess: (job) => {
      setFile(null);
      qc.invalidateQueries({ queryKey: ['dubs'] });
      onCreated(job.id);
    },
    onError: (e: Error) =>
      toast({ title: "Couldn't start", description: e.message, variant: 'destructive' }),
  });

  return (
    <section className="rounded-2xl border border-border p-4 space-y-3 bg-card/40">
      <button
        type="button"
        className={cn(
          'w-full rounded-xl border-2 border-dashed p-5 text-center text-sm cursor-pointer transition-colors',
          file ? 'border-accent/60 bg-accent/5' : 'border-border hover:bg-muted/40',
        )}
        onClick={() => inputRef.current?.click()}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          const f = e.dataTransfer.files?.[0];
          if (f) setFile(f);
        }}
        data-testid="dub-drop"
      >
        <Upload className="h-5 w-5 mx-auto mb-2 text-muted-foreground" />
        {file ? (
          <span className="font-medium">{file.name}</span>
        ) : (
          <span className="text-muted-foreground">
            Drop a video or recording here, or click to choose (MP4, MOV, WAV, MP3, M4A…)
          </span>
        )}
      </button>
      <input
        ref={inputRef}
        type="file"
        accept="audio/*,video/*"
        className="hidden"
        onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        data-testid="dub-file"
      />
      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <div className="text-xs text-muted-foreground">From</div>
          <Select value={source} onValueChange={setSource}>
            <SelectTrigger className="h-9 w-44 text-sm">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={AUTO}>Auto-detect</SelectItem>
              {langs?.languages.map((l) => (
                <SelectItem key={l.code} value={l.code}>
                  {l.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <div className="text-xs text-muted-foreground">To</div>
          <Select value={target} onValueChange={setTarget}>
            <SelectTrigger className="h-9 w-44 text-sm" data-testid="dub-target">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {langs?.languages.map((l) => (
                <SelectItem key={l.code} value={l.code}>
                  {l.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <Button
          onClick={() => create.mutate()}
          disabled={!file || create.isPending}
          className="ml-auto"
          data-testid="dub-start"
        >
          {create.isPending ? (
            <Loader2 className="h-4 w-4 mr-2 animate-spin" />
          ) : (
            <Languages className="h-4 w-4 mr-2" />
          )}
          Transcribe & translate
        </Button>
      </div>
    </section>
  );
}

function DubView({ id, onDeleted }: { id: string; onDeleted: () => void }) {
  const qc = useQueryClient();
  const { toast } = useToast();
  const { data: langs } = useLanguages();
  const { data: profiles = [] } = useProfiles();
  const { data: job } = useQuery({
    queryKey: ['dub', id],
    queryFn: () => apiClient.getDub(id),
    refetchInterval: (q) =>
      q.state.data?.status === 'analyzing' || q.state.data?.status === 'synthesizing'
        ? 1500
        : false,
  });
  const [engine, setEngine] = useState(PERSONA_MODEL);
  const [keepOriginal, setKeepOriginal] = useState(0);

  const prevStatus = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (job && prevStatus.current && prevStatus.current !== job.status) {
      qc.invalidateQueries({ queryKey: ['dubs'] });
    }
    prevStatus.current = job?.status;
  }, [job, qc]);

  const update = useMutation({
    mutationFn: (data: Parameters<typeof apiClient.updateDub>[1]) => apiClient.updateDub(id, data),
    onSuccess: (j) => qc.setQueryData(['dub', id], j),
    onError: (e: Error) =>
      toast({ title: "Couldn't save", description: e.message, variant: 'destructive' }),
  });
  const synth = useMutation({
    mutationFn: () =>
      apiClient.synthesizeDub(id, engine === PERSONA_MODEL ? null : engine, keepOriginal / 100),
    onSuccess: (j) => {
      qc.setQueryData(['dub', id], j);
      qc.invalidateQueries({ queryKey: ['dubs'] });
    },
    onError: (e: Error) =>
      toast({ title: "Couldn't start voicing", description: e.message, variant: 'destructive' }),
  });
  const remove = useMutation({
    mutationFn: () => apiClient.deleteDub(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['dubs'] });
      onDeleted();
    },
    onError: (e: Error) =>
      toast({ title: "Couldn't delete", description: e.message, variant: 'destructive' }),
  });

  if (!job) {
    return <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />;
  }

  const langName = (code: string | null) =>
    langs?.languages.find((l) => l.code === code)?.name ?? (code ? code : 'Detected');
  const busy = job.status === 'analyzing' || job.status === 'synthesizing';
  const editable = !busy;
  const engines = Object.entries(langs?.engines ?? {})
    .filter(([, codes]) => codes.includes(job.target_language))
    .map(([e]) => e);
  const usedSpeakers = Array.from(new Set(job.segments.map((s) => s.speaker))).sort();
  const missing = usedSpeakers.filter((s) => !job.speaker_profiles[String(s)]);
  const doneCount = job.segments.filter((s) => s.status === 'done').length;

  return (
    <section className="space-y-5" data-testid="dub-view">
      <div className="flex items-center gap-3">
        <div className="min-w-0">
          <div className="font-medium truncate">{job.filename}</div>
          <div className="text-xs text-muted-foreground">
            {langName(job.source_language)} → {langName(job.target_language)}
            {job.duration ? ` · ${fmt(job.duration)}` : ''}
            {job.segments.length ? ` · ${job.segments.length} lines` : ''}
          </div>
        </div>
        <Button
          variant="ghost"
          size="icon"
          className="ml-auto"
          onClick={() => remove.mutate()}
          disabled={busy}
          aria-label="Delete this dub"
        >
          <Trash2 className="h-4 w-4" />
        </Button>
      </div>

      {busy && (
        <div className="rounded-xl border border-border p-4 space-y-2" data-testid="dub-progress">
          <div className="text-sm flex items-center gap-2">
            <Loader2 className="h-4 w-4 animate-spin text-accent" />
            {job.stage || STATUS_LABEL[job.status]}
          </div>
          <Progress value={Math.round(job.progress * 100)} />
          {job.status === 'synthesizing' && (
            <div className="text-xs text-muted-foreground">
              {doneCount} of {job.segments.length} lines voiced
            </div>
          )}
        </div>
      )}

      {job.status === 'failed' && job.error && (
        <div className="rounded-xl border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {job.error}
        </div>
      )}

      {job.status === 'done' && <DubResult job={job} />}

      {job.segments.length > 0 && (
        <>
          <div className="rounded-xl border border-border p-4 space-y-3">
            <div className="text-sm font-medium flex items-center gap-2">
              <Users className="h-4 w-4 text-accent" /> Speakers
              <span className="text-xs text-muted-foreground font-normal">
                Rename each voice and choose which Persona speaks it
              </span>
            </div>
            {usedSpeakers.map((s) => (
              <div key={s} className="flex flex-wrap items-center gap-2">
                <Input
                  className="h-8 w-40 text-sm"
                  defaultValue={job.speakers[s]}
                  disabled={!editable}
                  onBlur={(e) => {
                    const names = [...job.speakers];
                    if (e.target.value.trim() && e.target.value !== names[s]) {
                      names[s] = e.target.value.trim();
                      update.mutate({ speakers: names });
                    }
                  }}
                  aria-label={`Name for ${job.speakers[s]}`}
                />
                <span className="text-xs text-muted-foreground w-20">
                  {job.segments.filter((x) => x.speaker === s).length} lines
                </span>
                <Select
                  value={job.speaker_profiles[String(s)] ?? ''}
                  onValueChange={(v) =>
                    update.mutate({ speaker_profiles: { ...job.speaker_profiles, [String(s)]: v } })
                  }
                  disabled={!editable}
                >
                  <SelectTrigger
                    className={cn(
                      'h-8 w-56 text-sm',
                      !job.speaker_profiles[String(s)] && 'border-accent/60',
                    )}
                    data-testid={`speaker-persona-${s}`}
                  >
                    <SelectValue placeholder="Choose a Persona" />
                  </SelectTrigger>
                  <SelectContent>
                    {profiles.map((p) => (
                      <SelectItem key={p.id} value={p.id}>
                        {p.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ))}
          </div>

          <div
            className="rounded-xl border border-border divide-y divide-border"
            data-testid="dub-lines"
          >
            <div className="hidden md:grid grid-cols-[6.5rem_1fr_1fr_3.5rem] gap-3 px-3 py-2 text-xs text-muted-foreground">
              <span>Time</span>
              <span>Original</span>
              <span>{langName(job.target_language)}</span>
              <span />
            </div>
            {job.segments.map((seg) => (
              <LineRow
                key={seg.index}
                job={job}
                seg={seg}
                editable={editable}
                onSave={(patch) => update.mutate({ segments: [{ index: seg.index, ...patch }] })}
              />
            ))}
          </div>

          <div className="rounded-xl border border-border p-4 flex flex-wrap items-end gap-5">
            <div className="space-y-1">
              <div className="text-xs text-muted-foreground">Voice model</div>
              <Select value={engine} onValueChange={setEngine} disabled={!editable}>
                <SelectTrigger className="h-9 w-60 text-sm">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={PERSONA_MODEL}>Each Persona's own model</SelectItem>
                  {engines.map((e) => (
                    <SelectItem key={e} value={e}>
                      {ENGINE_LABELS[e] ?? e}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2 w-56">
              <div className="text-xs text-muted-foreground">
                Keep the original underneath: {keepOriginal}%
              </div>
              <Slider
                value={[keepOriginal]}
                min={0}
                max={40}
                step={5}
                onValueChange={([v]) => setKeepOriginal(v)}
                disabled={!editable}
              />
            </div>
            <Button
              className="ml-auto"
              onClick={() => synth.mutate()}
              disabled={!editable || missing.length > 0 || synth.isPending}
              title={missing.length ? 'Choose a Persona for every speaker first' : undefined}
              data-testid="dub-synthesize"
            >
              <Wand2 className="h-4 w-4 mr-2" />
              {job.status === 'done' ? 'Voice again' : 'Voice the dub'}
            </Button>
          </div>
        </>
      )}
    </section>
  );
}

function LineRow({
  job,
  seg,
  editable,
  onSave,
}: {
  job: DubJob;
  seg: DubSegment;
  editable: boolean;
  onSave: (patch: { text?: string; translation?: string; speaker?: number }) => void;
}) {
  const [text, setText] = useState(seg.text);
  const [translation, setTranslation] = useState(seg.translation);
  useEffect(() => setText(seg.text), [seg.text]);
  useEffect(() => setTranslation(seg.translation), [seg.translation]);
  const slot = seg.end - seg.start;

  return (
    <div className="grid grid-cols-1 md:grid-cols-[6.5rem_1fr_1fr_3.5rem] gap-2 md:gap-3 px-3 py-2 items-start">
      <div className="text-xs text-muted-foreground pt-1.5 flex md:block items-center gap-2 md:space-y-1">
        <div>{fmt(seg.start)}</div>
        {job.speakers.length > 1 ? (
          <select
            className="bg-transparent text-xs border border-border rounded px-1 py-0.5 max-w-full"
            value={seg.speaker}
            disabled={!editable}
            onChange={(e) => onSave({ speaker: Number(e.target.value) })}
            aria-label="Speaker"
          >
            {job.speakers.map((name, i) => (
              <option key={name} value={i}>
                {name}
              </option>
            ))}
          </select>
        ) : null}
      </div>
      <div className="space-y-1">
        <Textarea
          className="min-h-[2.5rem] text-sm resize-none"
          rows={2}
          value={text}
          disabled={!editable}
          onChange={(e) => setText(e.target.value)}
          onBlur={() => text !== seg.text && onSave({ text })}
        />
        <ClipButton url={apiClient.dubClipUrl(job.id, seg.index, 'src')} label="Play original" />
      </div>
      <div className="space-y-1">
        <Textarea
          className={cn(
            'min-h-[2.5rem] text-sm resize-none',
            seg.status === 'failed' && 'border-destructive/60',
          )}
          rows={2}
          value={translation}
          disabled={!editable}
          onChange={(e) => setTranslation(e.target.value)}
          onBlur={() => translation !== seg.translation && onSave({ translation })}
        />
        {seg.status === 'done' && (
          <ClipButton
            url={apiClient.dubClipUrl(
              job.id,
              seg.index,
              'dub',
              Math.round(job.created + job.progress * 1000),
            )}
            label="Play dub"
          />
        )}
        {seg.error && <div className="text-xs text-destructive">{seg.error}</div>}
      </div>
      <div className="text-[11px] text-muted-foreground md:pt-1.5 md:text-right">
        {slot.toFixed(1)}s
        {seg.speedup && seg.speedup > 1.01 ? (
          <div title="Sped up to fit the original timing">×{seg.speedup.toFixed(2)}</div>
        ) : null}
      </div>
    </div>
  );
}

function ClipButton({ url, label }: { url: string; label: string }) {
  const [playing, setPlaying] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => audio.current?.pause(), []);
  return (
    <button
      type="button"
      className="text-xs text-muted-foreground hover:text-foreground flex items-center gap-1"
      onClick={() => {
        if (playing) {
          audio.current?.pause();
          setPlaying(false);
          return;
        }
        audio.current?.pause();
        audio.current = new Audio(url);
        audio.current.onended = () => setPlaying(false);
        audio.current.play().then(
          () => setPlaying(true),
          () => setPlaying(false),
        );
      }}
    >
      {playing ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
      {label}
    </button>
  );
}

function DubResult({ job }: { job: DubJob }) {
  const files: { kind: string; label: string }[] = [
    job.outputs.video ? { kind: 'video', label: 'Dubbed video (MP4)' } : null,
    job.outputs.audio ? { kind: 'audio', label: 'Dubbed audio (WAV)' } : null,
    job.outputs.srt_translated ? { kind: 'srt_translated', label: 'Translated subtitles' } : null,
    job.outputs.srt_original ? { kind: 'srt_original', label: 'Original subtitles' } : null,
    { kind: 'bundle', label: 'Everything (ZIP)' },
  ].filter(Boolean) as { kind: string; label: string }[];
  const v = Math.round(job.created + job.progress);
  return (
    <div
      className="rounded-xl border border-accent/40 bg-accent/5 p-4 space-y-3"
      data-testid="dub-result"
    >
      <div className="text-sm font-medium">{job.stage || 'Done'}</div>
      {job.outputs.video ? (
        // biome-ignore lint/a11y/useMediaCaption: subtitles are embedded in the file
        <video
          controls
          className="w-full max-h-[22rem] rounded-lg bg-black"
          src={`${apiClient.dubDownloadUrl(job.id, 'video')}?v=${v}`}
        />
      ) : (
        // biome-ignore lint/a11y/useMediaCaption: subtitles are offered as a download
        <audio
          controls
          className="w-full"
          src={`${apiClient.dubDownloadUrl(job.id, 'audio')}?v=${v}`}
        />
      )}
      <div className="flex flex-wrap gap-2">
        {files.map((f) => (
          <a key={f.kind} href={apiClient.dubDownloadUrl(job.id, f.kind)} download>
            <Button variant="outline" size="sm">
              <Download className="h-3.5 w-3.5 mr-1.5" />
              {f.label}
            </Button>
          </a>
        ))}
      </div>
    </div>
  );
}
