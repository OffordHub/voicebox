/** Delivery styles a voice sample can be tagged with (mirrors backend/services/sample_selection.py). */
export const SAMPLE_STYLES = [
  { value: 'natural', emoji: '🙂' },
  { value: 'calm', emoji: '😌' },
  { value: 'happy', emoji: '😊' },
  { value: 'excited', emoji: '🤩' },
  { value: 'curious', emoji: '🤔' },
  { value: 'serious', emoji: '😐' },
  { value: 'sad', emoji: '😢' },
  { value: 'silly', emoji: '🤪' },
  { value: 'whisper', emoji: '🤫' },
  { value: 'singing', emoji: '🎵' },
] as const;

export type SampleStyle = (typeof SAMPLE_STYLES)[number]['value'];

/** Styles that are never used to clone speech. */
export const NON_SPEECH_STYLES: readonly SampleStyle[] = ['singing'];

export function sampleStyleEmoji(style: string | null | undefined): string {
  return SAMPLE_STYLES.find((s) => s.value === (style || 'natural'))?.emoji ?? '🙂';
}
