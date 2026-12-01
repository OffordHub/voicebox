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
  busy,
  onAddToSuggestion,
  onCreateNew,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  profileName: string;
  suggestion: VoiceprintMatch | null;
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
          <DialogTitle>{t('voiceCheck.mismatchTitle', { name: profileName })}</DialogTitle>
          <DialogDescription>
            {suggestion
              ? t('voiceCheck.soundsLike', { name: suggestion.name })
              : t('voiceCheck.noOtherMatch')}
          </DialogDescription>
        </DialogHeader>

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
            {t('voiceCheck.confirm', { name: profileName })}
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
