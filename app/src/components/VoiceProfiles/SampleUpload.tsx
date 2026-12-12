import { zodResolver } from '@hookform/resolvers/zod';
import { Mic, Monitor, Upload } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useForm } from 'react-hook-form';
import * as z from 'zod';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@/components/ui/form';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Textarea } from '@/components/ui/textarea';
import { useToast } from '@/components/ui/use-toast';
import { useAudioPlayer } from '@/lib/hooks/useAudioPlayer';
import { useAudioRecording } from '@/lib/hooks/useAudioRecording';
import { useAddSample, useProfile } from '@/lib/hooks/useProfiles';
import { useSystemAudioCapture } from '@/lib/hooks/useSystemAudioCapture';
import { useSamplePreparation } from '@/lib/hooks/useSamplePreparation';
import { useTranscription } from '@/lib/hooks/useTranscription';
import { usePlatform } from '@/platform/PlatformContext';
import { useUIStore } from '@/stores/uiStore';
import { apiClient } from '@/lib/api/client';
import type { VoiceprintMatch } from '@/lib/api/types';
import { useTranslation } from 'react-i18next';
import { AudioSampleRecording } from './AudioSampleRecording';
import { AudioSampleSystem } from './AudioSampleSystem';
import { AudioSampleUpload } from './AudioSampleUpload';
import { KeepNaturalToggle } from './KeepNaturalToggle';
import { SamplePrepNotice } from './SamplePrepNotice';
import { SampleStylePicker } from './SampleStylePicker';
import { VoiceMismatchDialog } from './VoiceMismatchDialog';
import type { SampleStyle } from '@/lib/constants/sampleStyles';

const sampleSchema = z.object({
  file: z.instanceof(File, { message: 'Please select an audio file' }),
  referenceText: z
    .string()
    .min(1, 'Reference text is required')
    .max(1000, 'Reference text must be less than 1000 characters'),
});

type SampleFormValues = z.infer<typeof sampleSchema>;

interface SampleUploadProps {
  profileId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function SampleUpload({ profileId, open, onOpenChange }: SampleUploadProps) {
  const platform = usePlatform();
  const addSample = useAddSample();
  const transcribe = useTranscription();
  const { t } = useTranslation();
  const samplePrep = useSamplePreparation();
  const [style, setStyle] = useState<SampleStyle>('natural');
  const [mismatch, setMismatch] = useState<{
    data: SampleFormValues;
    suggestion: VoiceprintMatch | null;
    target: VoiceprintMatch | null;
    matches: VoiceprintMatch[];
  } | null>(null);
  const setProfileFormDraft = useUIStore((state) => state.setProfileFormDraft);
  const setProfileDialogOpen = useUIStore((state) => state.setProfileDialogOpen);
  const setEditingProfileId = useUIStore((state) => state.setEditingProfileId);
  const { data: profile } = useProfile(profileId);
  const { toast } = useToast();
  const [mode, setMode] = useState<'upload' | 'record' | 'system'>('upload');
  const { isPlaying, playPause, cleanup: cleanupAudio } = useAudioPlayer();

  const form = useForm<SampleFormValues>({
    resolver: zodResolver(sampleSchema),
    defaultValues: {
      referenceText: '',
    },
  });

  const selectedFile = form.watch('file');

  const {
    isRecording,
    duration,
    error: recordingError,
    startRecording,
    stopRecording,
    cancelRecording,
  } = useAudioRecording({
    maxDurationSeconds: 45,
    onRecordingComplete: (blob, recordedDuration) => {
      // Convert blob to File object
      const file = new File([blob], `recording-${Date.now()}.webm`, {
        type: blob.type || 'audio/webm',
      }) as File & { recordedDuration?: number };
      // Store the actual recorded duration to bypass metadata reading issues on Windows
      if (recordedDuration !== undefined) {
        file.recordedDuration = recordedDuration;
      }
      void acceptSampleFile(file);
      toast({
        title: 'Recording complete',
        description: 'Audio has been recorded successfully.',
      });
    },
  });

  const {
    isRecording: isSystemRecording,
    duration: systemDuration,
    error: systemRecordingError,
    isSupported: isSystemAudioSupported,
    startRecording: startSystemRecording,
    stopRecording: stopSystemRecording,
    cancelRecording: cancelSystemRecording,
  } = useSystemAudioCapture({
    maxDurationSeconds: 45,
    onRecordingComplete: (blob, recordedDuration) => {
      // Convert blob to File object
      const file = new File([blob], `system-audio-${Date.now()}.wav`, {
        type: blob.type || 'audio/wav',
      }) as File & { recordedDuration?: number };
      // Store the actual recorded duration to bypass metadata reading issues on Windows
      if (recordedDuration !== undefined) {
        file.recordedDuration = recordedDuration;
      }
      void acceptSampleFile(file);
      toast({
        title: 'System audio captured',
        description: 'Audio has been captured successfully.',
      });
    },
  });

  // Show recording errors
  useEffect(() => {
    if (recordingError) {
      toast({
        title: 'Recording error',
        description: recordingError,
        variant: 'destructive',
      });
    }
  }, [recordingError, toast]);

  // Show system audio recording errors
  useEffect(() => {
    if (systemRecordingError) {
      toast({
        title: 'System audio capture error',
        description: systemRecordingError,
        variant: 'destructive',
      });
    }
  }, [systemRecordingError, toast]);

  // Trim a new sample to its cleanest stretch and pre-fill the matching transcript.
  async function acceptSampleFile(file: File, natural: boolean = samplePrep.keepNatural) {
    form.setValue('referenceText', '');
    const prepared = await samplePrep.prepare(file, profile?.language, (text) => {
      // Transcript arrived after the Whisper model finished downloading.
      if (!form.getValues('referenceText')?.trim()) {
        form.setValue('referenceText', text, { shouldValidate: true });
      }
    }, natural);
    form.setValue('file', prepared ? prepared.file : file, { shouldValidate: true });
    if (prepared?.transcript) {
      form.setValue('referenceText', prepared.transcript, { shouldValidate: true });
    }
  }

  async function handleTranscribe() {
    const file = form.getValues('file');
    if (!file) {
      toast({
        title: 'No file selected',
        description: 'Please select an audio file first.',
        variant: 'destructive',
      });
      return;
    }

    try {
      const language = profile?.language as 'en' | 'zh' | undefined;
      const result = await transcribe.mutateAsync({ file, language });

      form.setValue('referenceText', result.text, { shouldValidate: true });
    } catch (error) {
      toast({
        title: 'Transcription failed',
        description: error instanceof Error ? error.message : 'Failed to transcribe audio',
        variant: 'destructive',
      });
    }
  }

  async function onSubmit(data: SampleFormValues) {
    // Does this sound like the Persona? Unless it clearly does, and no other
    // Persona fits better, ask where it belongs before saving.
    const check = await apiClient.checkVoiceprint(data.file, profileId).catch(() => null);
    const verdict = check?.available ? check.profile?.verdict : undefined;
    if (check?.available && (verdict === 'mismatch' || verdict === 'different' || check.suggestion)) {
      setMismatch({
        data,
        suggestion: check.suggestion,
        target: check.profile,
        matches: check.matches,
      });
      return;
    }
    await saveSample(profileId, data, { confirmed: false });
  }

  async function saveSample(
    targetProfileId: string,
    data: SampleFormValues,
    opts: { confirmed: boolean; different?: boolean; targetName?: string },
  ) {
    try {
      await addSample.mutateAsync({
        profileId: targetProfileId,
        file: data.file,
        referenceText: data.referenceText,
        confirmedByUser: opts.confirmed,
        style,
      });

      toast({
        title: opts.targetName
          ? t('voiceCheck.addedTo', { name: opts.targetName })
          : 'Sample added',
        description: opts.different
          ? t('voiceCheck.differentNote', { name: profile?.name ?? '' })
          : 'Audio sample has been added successfully.',
      });

      setMismatch(null);
      handleOpenChange(false);
    } catch (error) {
      toast({
        title: 'Error',
        description: error instanceof Error ? error.message : 'Failed to add sample',
        variant: 'destructive',
      });
    }
  }

  async function createPersonaFromSample(data: SampleFormValues) {
    const buffer = await data.file.arrayBuffer();
    let binary = '';
    const bytes = new Uint8Array(buffer);
    for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
    setProfileFormDraft({
      name: '',
      description: '',
      language: profile?.language ?? 'en',
      personality: '',
      referenceText: data.referenceText,
      sampleMode: 'upload',
      voiceSource: 'clone',
      sampleFileName: data.file.name,
      sampleFileType: data.file.type || 'audio/wav',
      // ProfileForm restores drafts from a data URL (data:<type>;base64,<data>).
      sampleFileData: `data:${data.file.type || 'audio/wav'};base64,${btoa(binary)}`,
    });
    setMismatch(null);
    handleOpenChange(false);
    setEditingProfileId(null);
    setProfileDialogOpen(true);
  }

  function handleOpenChange(newOpen: boolean) {
    if (!newOpen) {
      form.reset();
      samplePrep.reset();
      setStyle('natural');
      setMode('upload');
      if (isRecording) {
        cancelRecording();
      }
      if (isSystemRecording) {
        cancelSystemRecording();
      }
      cleanupAudio();
    }
    onOpenChange(newOpen);
  }

  function handleCancelRecording() {
    if (mode === 'record') {
      cancelRecording();
    } else if (mode === 'system') {
      cancelSystemRecording();
    }
    form.resetField('file');
    // A cancelled take's transcript must not carry over to the next recording.
    form.setValue('referenceText', '');
    form.clearErrors('referenceText');
    samplePrep.reset();
    cleanupAudio();
  }

  function handlePlayPause() {
    const file = form.getValues('file');
    playPause(file);
  }

  return (
    <>
      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add Audio Sample</DialogTitle>
            <DialogDescription>
              Upload an audio file and provide the reference text that matches the audio.
            </DialogDescription>
          </DialogHeader>

          <Form {...form}>
            <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-4">
              <Tabs
                value={mode}
                onValueChange={(v) => setMode(v as 'upload' | 'record' | 'system')}
              >
                <TabsList
                  className={`grid w-full ${platform.metadata.isTauri && isSystemAudioSupported ? 'grid-cols-3' : 'grid-cols-2'}`}
                >
                  <TabsTrigger value="upload" className="flex items-center gap-2">
                    <Upload className="h-4 w-4 shrink-0" />
                    Upload
                  </TabsTrigger>
                  <TabsTrigger value="record" className="flex items-center gap-2">
                    <Mic className="h-4 w-4 shrink-0" />
                    Record
                  </TabsTrigger>
                  {platform.metadata.isTauri && isSystemAudioSupported && (
                    <TabsTrigger value="system" className="flex items-center gap-2">
                      <Monitor className="h-4 w-4 shrink-0" />
                      System Audio
                    </TabsTrigger>
                  )}
                </TabsList>

                <TabsContent value="upload" className="space-y-4">
                  <FormField
                    control={form.control}
                    name="file"
                    render={({ field: { onChange, name } }) => (
                      <AudioSampleUpload
                        file={selectedFile}
                        onFileChange={(f) => {
                          if (f) {
                            void acceptSampleFile(f);
                          } else {
                            samplePrep.reset();
                            onChange(f);
                          }
                        }}
                        onTranscribe={handleTranscribe}
                        onPlayPause={handlePlayPause}
                        isPlaying={isPlaying}
                        isTranscribing={transcribe.isPending}
                        fieldName={name}
                      />
                    )}
                  />
                </TabsContent>

                <TabsContent value="record" className="space-y-4">
                  <FormField
                    control={form.control}
                    name="file"
                    render={() => (
                      <AudioSampleRecording
                        file={selectedFile}
                        isRecording={isRecording}
                        duration={duration}
                        onStart={startRecording}
                        onStop={stopRecording}
                        onCancel={handleCancelRecording}
                        onTranscribe={handleTranscribe}
                        onPlayPause={handlePlayPause}
                        isPlaying={isPlaying}
                        isTranscribing={transcribe.isPending}
                      />
                    )}
                  />
                </TabsContent>

                {platform.metadata.isTauri && isSystemAudioSupported && (
                  <TabsContent value="system" className="space-y-4">
                    <FormField
                      control={form.control}
                      name="file"
                      render={() => (
                        <AudioSampleSystem
                          file={selectedFile}
                          isRecording={isSystemRecording}
                          duration={systemDuration}
                          onStart={startSystemRecording}
                          onStop={stopSystemRecording}
                          onCancel={handleCancelRecording}
                          onTranscribe={handleTranscribe}
                          onPlayPause={handlePlayPause}
                          isPlaying={isPlaying}
                          isTranscribing={transcribe.isPending}
                        />
                      )}
                    />
                  </TabsContent>
                )}
              </Tabs>

              <KeepNaturalToggle
                id="keep-natural-add"
                checked={samplePrep.keepNatural}
                onChange={(v) => {
                  samplePrep.setKeepNatural(v);
                  if (samplePrep.original) void acceptSampleFile(samplePrep.original, v);
                }}
              />

              <SamplePrepNotice
                isPreparing={samplePrep.isPreparing}
                result={samplePrep.result}
                error={samplePrep.error}
              />

              <div className="space-y-1.5">
                <div className="text-sm font-medium">{t('sampleStyle.label')}</div>
                <SampleStylePicker value={style} onChange={setStyle} />
                <p className="text-xs text-muted-foreground">
                  {style === 'singing' ? t('sampleStyle.singingNote') : t('sampleStyle.hint')}
                </p>
              </div>

              <FormField
                control={form.control}
                name="referenceText"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Reference Text</FormLabel>
                    <FormControl>
                      <Textarea
                        placeholder="Enter the exact text spoken in the audio..."
                        className="min-h-[100px]"
                        {...field}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <div className="flex gap-2 justify-end">
                <Button type="button" variant="outline" onClick={() => handleOpenChange(false)}>
                  Cancel
                </Button>
                <Button type="submit" disabled={addSample.isPending}>
                  {addSample.isPending ? 'Uploading...' : 'Add Sample'}
                </Button>
              </div>
            </form>
          </Form>
        </DialogContent>
      </Dialog>
      <VoiceMismatchDialog
        open={!!mismatch}
        profileName={profile?.name ?? ''}
        suggestion={mismatch?.suggestion ?? null}
        target={mismatch?.target ?? null}
        matches={mismatch?.matches ?? []}
        busy={addSample.isPending}
        onAddToSuggestion={() => {
          if (mismatch?.suggestion) {
            void saveSample(mismatch.suggestion.profile_id, mismatch.data, {
              confirmed: false,
              targetName: mismatch.suggestion.name,
            });
          }
        }}
        onCreateNew={() => mismatch && void createPersonaFromSample(mismatch.data)}
        onConfirm={() => mismatch && void saveSample(profileId, mismatch.data, { confirmed: true })}
        onCancel={() => setMismatch(null)}
      />
    </>
  );
}
