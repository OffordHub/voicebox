import { UserPlus, UserRoundCheck, UsersRound } from 'lucide-react';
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
import type { VoiceprintMatch } from '@/lib/api/types';

/**
 * Shown when a sample doesn't sound like the Persona it's being added to.
 * Offers the Persona it sounds most like, a new Persona, or "yes, it's them"
 * (children and people doing voices can vary a lot).
 */
export function VoiceMismatchDialog({
  open,
  profileName,
  suggestion,
  target,
  matches,
  busy,
  onAddToSuggestion,
  onCreateNew,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  profileName: string;
  suggestion: VoiceprintMatch | null;
  /** The check result for the Persona the sample is being added to. */
  target?: VoiceprintMatch | null;
  /** Every Persona's score, best first; shown so the user can see how close each was. */
  matches?: VoiceprintMatch[];
  busy?: boolean;
  onAddToSuggestion: () => void;
  onCreateNew: () => void;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onCancel()}>
      <DialogContent className="sm:max-w-md" data-testid="voice-mismatch-dialog">
        <DialogHeader>
          <DialogTitle>
            {target?.verdict === 'mismatch'
              ? t('voiceCheck.mismatchTitle', { name: profileName })
              : suggestion
                ? t('voiceCheck.betterMatchTitle', { name: profileName, other: suggestion.name })
                : t('voiceCheck.differentTitle', { name: profileName })}
          </DialogTitle>
          <DialogDescription>
            {suggestion
              ? t('voiceCheck.soundsLike', { name: suggestion.name })
              : t('voiceCheck.noOtherMatch')}
          </DialogDescription>
        </DialogHeader>

        {matches && matches.length > 0 && (
          <p className="text-xs text-muted-foreground" data-testid="voice-match-scores">
            {t('voiceCheck.scores')}{' '}
            {matches
              .filter((m) => m.similarity != null)
              .map((m) => `${m.name} ${Math.round((m.similarity ?? 0) * 100)}%`)
              .join(' · ')}
          </p>
        )}

        <div className="space-y-2">
          {suggestion && (
            <Button className="w-full justify-start" onClick={onAddToSuggestion} disabled={busy}>
              <UsersRound className="h-4 w-4 mr-2" />
              {t('voiceCheck.addToOther', { name: suggestion.name })}
            </Button>
          )}
          <Button
            variant="outline"
            className="w-full justify-start"
            onClick={onCreateNew}
            disabled={busy}
          >
            <UserPlus className="h-4 w-4 mr-2" />
            {t('voiceCheck.createNew')}
          </Button>
          <Button
            variant="outline"
            className="w-full justify-start"
            onClick={onConfirm}
            disabled={busy}
          >
            <UserRoundCheck className="h-4 w-4 mr-2" />
            {target?.verdict === 'mismatch' || suggestion
              ? t('voiceCheck.confirm', { name: profileName })
              : t('voiceCheck.confirmDifferent', { name: profileName })}
          </Button>
          <p className="text-xs text-muted-foreground px-1">{t('voiceCheck.confirmHint')}</p>
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {t('common.cancel', 'Cancel')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
