import { useCallback, useState } from 'react';
import { apiClient } from '@/lib/api/client';
import type { SamplePrepareResponse } from '@/lib/api/types';

type FileWithDuration = File & { recordedDuration?: number };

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

  const prepare = useCallback(
    async (
      file: File,
      language?: string,
    ): Promise<{ file: File; transcript: string | null; result: SamplePrepareResponse } | null> => {
      setIsPreparing(true);
      setError(null);
      try {
        const res = await apiClient.prepareSample(file, language);
        setResult(res);
        return {
          file: base64ToFile(res.audio_base64, res.mime_type, res.kept_seconds),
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
    [],
  );

  const reset = useCallback(() => {
    setResult(null);
    setError(null);
  }, []);

  return { prepare, isPreparing, result, error, reset };
}
