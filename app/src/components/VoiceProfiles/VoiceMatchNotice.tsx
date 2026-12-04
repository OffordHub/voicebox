import { UsersRound } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import type { VoiceprintMatch } from '@/lib/api/types';

/** While creating a Persona: "this sounds like Sophia, add it to her instead?" */
export function VoiceMatchNotice({
  match,
  busy,
  onAddToExisting,
  onDismiss,
}: {
  match: VoiceprintMatch | null;
  busy?: boolean;
  onAddToExisting: () => void;
  onDismiss: () => void;
}) {
  const { t } = useTranslation();
  if (!match) return null;
  return (
    <div
      className="rounded-lg border border-accent/40 bg-accent/5 p-3 text-sm space-y-2"
      data-testid="voice-match-notice"
    >
      <div className="flex items-center gap-2 font-medium">
        <UsersRound className="h-4 w-4 text-accent" />
        {t('voiceCheck.existingMatch', { name: match.name })}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" onClick={onAddToExisting} disabled={busy}>
          {t('voiceCheck.addToOther', { name: match.name })}
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={onDismiss} disabled={busy}>
          {t('voiceCheck.keepCreating')}
        </Button>
      </div>
    </div>
  );
}
