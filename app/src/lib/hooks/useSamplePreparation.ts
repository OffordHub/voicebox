import { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient } from '@/lib/api/client';
import type { SamplePrepareResponse } from '@/lib/api/types';
import type { LanguageCode } from '@/lib/constants/languages';

type FileWithDuration = File & { recordedDuration?: number };

const LATE_TRANSCRIPT_RETRY_MS = 8000;
const LATE_TRANSCRIPT_TIMEOUT_MS = 10 * 60 * 1000;

function base64ToFile(b64: string, mime: string, seconds: number): FileWithDuration {
  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  // "recording-" prefix keeps the form's duration fallback for recorded files.
  const file = new File([bytes], `recording-prepared-${Date.now()}.wav`, {
    type: mime,
  }) as FileWithDuration;
  file.recordedDuration = seconds;
  return file;
}

/**
 * Sends a freshly recorded or uploaded voice sample to the backend, which keeps
 * its cleanest 8-20 s (cut only at pauses, with a silent buffer at each end)
 * and transcribes exactly that part. Audio and transcript then always match,
 * which stops cloners from speaking stray words before the requested text.
 */
export function useSamplePreparation() {
  const [isPreparing, setIsPreparing] = useState(false);
  const [result, setResult] = useState<SamplePrepareResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Keep natural pauses and up to ~29 s (on by default), or trim tighter.
  const [keepNatural, setKeepNatural] = useState(true);
  // The recording as captured, so it can be prepared again with the other setting.
  const [original, setOriginal] = useState<File | null>(null);
  // Bumped on every prepare/reset so a stale background retry stops itself.
  const runRef = useRef(0);

  useEffect(
    () => () => {
      runRef.current += 1;
    },
    [],
  );

  /**
   * No Whisper model was downloaded yet: keep retrying the transcription in
   * the background and hand the text over as soon as one is ready.
   */
  const pollTranscript = useCallback(
    async (
      run: number,
      file: File,
      language: string | undefined,
      onLate: (text: string) => void,
    ) => {
      const deadline = Date.now() + LATE_TRANSCRIPT_TIMEOUT_MS;
      while (Date.now() < deadline && runRef.current === run) {
        await new Promise((resolve) => setTimeout(resolve, LATE_TRANSCRIPT_RETRY_MS));
        if (runRef.current !== run) return;
        try {
          const res = await apiClient.transcribeAudio(file, language as LanguageCode | undefined);
          // A 202 ("still downloading") comes back without text.
          const text = typeof res?.text === 'string' ? res.text.trim() : '';
          if (text && runRef.current === run) {
            setResult((prev) =>
              prev ? { ...prev, transcript: text, transcript_status: 'ok' } : prev,
            );
            onLate(text);
            return;
          }
        } catch {
          // keep trying until the deadline
        }
      }
    },
    [],
  );

  const prepare = useCallback(
    async (
      file: File,
      language?: string,
      onLateTranscript?: (text: string) => void,
      natural: boolean = keepNatural,
    ): Promise<{ file: File; transcript: string | null; result: SamplePrepareResponse } | null> => {
      const run = ++runRef.current;
      setIsPreparing(true);
      setError(null);
      setOriginal(file);
      try {
        const res = await apiClient.prepareSample(file, language, natural);
        setResult(res);
        const prepared = base64ToFile(res.audio_base64, res.mime_type, res.kept_seconds);
        if (res.transcript_status === 'downloading' && onLateTranscript) {
          void pollTranscript(run, prepared, language, onLateTranscript);
        }
        return {
          file: prepared,
          transcript: res.transcript,
          result: res,
        };
      } catch (error) {
        console.error('Sample preparation failed; keeping the original file', error);
        setResult(null);
        setError(error instanceof Error ? error.message : String(error));
        return null;
      } finally {
        setIsPreparing(false);
      }
    },
    [pollTranscript, keepNatural],
  );

  const reset = useCallback(() => {
    runRef.current += 1;
    setOriginal(null);
    setResult(null);
    setError(null);
  }, []);

  return { prepare, isPreparing, result, error, reset, keepNatural, setKeepNatural, original };
}
