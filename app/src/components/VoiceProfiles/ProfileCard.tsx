import { useNavigate } from '@tanstack/react-router';
import {
  BookOpen,
  Download,
  Drama,
  GripVertical,
  Pencil,
  Sparkles,
  Trash2,
  Wand2,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { CircleButton } from '@/components/ui/circle-button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import type { VoiceProfileResponse } from '@/lib/api/types';
import { useDeleteProfile, useExportProfile } from '@/lib/hooks/useProfiles';
import { cn } from '@/lib/utils/cn';
import { CreateCharacterDialog } from './CreateCharacterDialog';
import type { DragHandleProps } from './ProfileList';
import { useServerStore } from '@/stores/serverStore';
import { useUIStore } from '@/stores/uiStore';

/** Human-readable display names for preset engine badges. */
const ENGINE_DISPLAY_NAMES: Record<string, string> = {
  kokoro: 'Kokoro',
  qwen_custom_voice: 'CustomVoice',
  qwen_voice_design: 'VoiceDesign',
};

const AVATAR_COLORS = [
  'from-amber-400 to-orange-500',
  'from-sky-400 to-indigo-500',
  'from-emerald-400 to-teal-500',
  'from-pink-400 to-rose-500',
  'from-violet-400 to-purple-500',
  'from-lime-400 to-green-500',
];

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return (
    ((parts[0]?.[0] ?? '') + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase() ||
    '?'
  );
}

/**
 * The Persona's picture as a full-height circle at the left end of the pill,
 * so its curve follows the pill's rounded edge. Initials on a color when
 * there's no picture.
 */
function PersonaAvatar({ profile }: { profile: VoiceProfileResponse }) {
  const serverUrl = useServerStore((state) => state.serverUrl);
  const [failed, setFailed] = useState(false);
  const hash = [...profile.name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);
  const showImage = !!profile.avatar_path && !failed;
  return (
    <div
      className={cn(
        'h-[76px] w-[76px] shrink-0 rounded-full overflow-hidden -ml-px flex items-center justify-center',
        !showImage && `bg-gradient-to-br ${AVATAR_COLORS[hash % AVATAR_COLORS.length]}`,
      )}
      data-testid="persona-avatar"
    >
      {showImage ? (
        <img
          src={`${serverUrl}/profiles/${profile.id}/avatar?v=${encodeURIComponent(profile.updated_at)}`}
          alt=""
          className="h-full w-full object-cover"
          onError={() => setFailed(true)}
        />
      ) : (
        <span className="text-xl font-semibold text-white drop-shadow-sm">
          {initials(profile.name)}
        </span>
      )}
    </div>
  );
}

interface ProfileCardProps {
  profile: VoiceProfileResponse;
  disabled?: boolean;
  /** Drag-to-reorder handle props (main page). */
  dragHandle?: DragHandleProps;
}

export function ProfileCard({ profile, disabled, dragHandle }: ProfileCardProps) {
  const { t } = useTranslation();
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);

  const deleteProfile = useDeleteProfile();
  const exportProfile = useExportProfile();
  const selectedProfileId = useUIStore((state) => state.selectedProfileId);
  const setSelectedProfileId = useUIStore((state) => state.setSelectedProfileId);
  const setSelectedVoiceId = useUIStore((state) => state.setSelectedVoiceId);
  const navigate = useNavigate();
  const [characterOpen, setCharacterOpen] = useState(false);

  const isSelected = selectedProfileId === profile.id;

  const handleSelect = () => {
    if (disabled && isSelected) {
      setSelectedProfileId(null);
      setTimeout(() => setSelectedProfileId(profile.id), 0);
      return;
    }
    setSelectedProfileId(isSelected ? null : profile.id);
  };

  const handleDeleteClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    setDeleteDialogOpen(true);
  };

  const handleDeleteConfirm = () => {
    deleteProfile.mutate(profile.id);
    setDeleteDialogOpen(false);
  };

  const handleExport = (e: React.MouseEvent) => {
    e.stopPropagation();
    exportProfile.mutate(profile.id);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    const target = e.target as HTMLElement;
    if (target.closest('button')) return;
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      handleSelect();
    }
  };

  const selectLabel = t(
    isSelected ? 'profiles.card.selectLabelSelected' : 'profiles.card.selectLabel',
    { name: profile.name, language: profile.language },
  );

  return (
    <>
      {/* biome-ignore lint/a11y/useSemanticElements: the pill contains its own buttons, so it can't be a <button> */}
      <div
        className={cn(
          'group relative flex items-center h-[76px] rounded-full border bg-card cursor-pointer transition-all overflow-hidden',
          disabled ? 'opacity-40 hover:opacity-60' : 'hover:shadow-md',
          isSelected && !disabled && 'ring-2 border-transparent ring-accent shadow-md',
        )}
        onClick={handleSelect}
        tabIndex={0}
        role="button"
        aria-label={selectLabel}
        aria-pressed={isSelected}
        onKeyDown={handleKeyDown}
        data-testid="persona-pill"
      >
        <PersonaAvatar profile={profile} />

        <div className="flex-1 min-w-0 pl-4 pr-2 py-2">
          <div className="flex items-center gap-1.5">
            <span className="text-base font-medium truncate min-w-0">{profile.name}</span>
            <Badge
              variant="outline"
              className="text-[10px] h-4 px-1 text-muted-foreground shrink-0"
            >
              {profile.language}
            </Badge>
            {profile.voice_type === 'preset' && (
              <Badge variant="secondary" className="text-[10px] h-4 px-1 shrink-0">
                {ENGINE_DISPLAY_NAMES[profile.preset_engine ?? ''] ?? profile.preset_engine}
              </Badge>
            )}
            {profile.voice_type === 'designed' && (
              <Badge variant="secondary" className="text-[10px] h-4 px-1 shrink-0">
                {t('profiles.card.designed')}
              </Badge>
            )}
            {profile.effects_chain && profile.effects_chain.length > 0 && (
              <Sparkles className="h-3.5 w-3.5 text-accent fill-accent shrink-0" />
            )}
            {profile.personality?.trim() && <Wand2 className="h-3.5 w-3.5 text-accent shrink-0" />}
          </div>
          <p className="text-xs text-muted-foreground truncate mt-0.5">
            {profile.description || t('profiles.card.noDescription')}
          </p>
        </div>

        {/* Housekeeping: only on hover */}
        <div className="hidden group-hover:flex group-focus-within:flex gap-0.5 items-center">
          <CircleButton
            icon={Download}
            onClick={handleExport}
            disabled={exportProfile.isPending}
            aria-label={t('profiles.card.export')}
            title={t('profiles.card.export')}
          />
          <CircleButton
            icon={Trash2}
            onClick={handleDeleteClick}
            disabled={deleteProfile.isPending}
            aria-label={t('profiles.card.delete')}
            title={t('profiles.card.delete')}
          />
        </div>

        {/* Jump-off points: always visible */}
        <div className="flex gap-0.5 items-center pr-5 pl-1" data-testid="persona-actions">
          <CircleButton
            icon={Pencil}
            onClick={(e) => {
              e.stopPropagation();
              setSelectedVoiceId(profile.id);
              void navigate({ to: '/voices' });
            }}
            aria-label={t('profiles.card.editVoice', { name: profile.name })}
            title={t('profiles.card.editVoice', { name: profile.name })}
          />
          <CircleButton
            icon={BookOpen}
            onClick={(e) => {
              e.stopPropagation();
              setSelectedProfileId(profile.id);
              void navigate({ to: '/stories' });
            }}
            aria-label={t('profiles.card.useInStory', { name: profile.name })}
            title={t('profiles.card.useInStory', { name: profile.name })}
          />
          {(profile.voice_type ?? 'cloned') === 'cloned' && (
            <CircleButton
              icon={Drama}
              onClick={(e) => {
                e.stopPropagation();
                setCharacterOpen(true);
              }}
              aria-label={t('profiles.card.createCharacter', { name: profile.name })}
              title={t('profiles.card.createCharacter', { name: profile.name })}
            />
          )}
          {dragHandle && (
            <button
              type="button"
              className="ml-1 cursor-grab active:cursor-grabbing text-muted-foreground/60 hover:text-foreground p-1 touch-none"
              aria-label={t('profiles.card.reorder', { name: profile.name })}
              title={t('profiles.card.reorder', { name: profile.name })}
              onClick={(e) => e.stopPropagation()}
              data-testid="persona-drag-handle"
              {...dragHandle}
            >
              <GripVertical className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      <CreateCharacterDialog
        profile={profile}
        open={characterOpen}
        onOpenChange={setCharacterOpen}
      />

      <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('profiles.deleteDialog.title')}</DialogTitle>
            <DialogDescription>
              {t('profiles.deleteDialog.body', { name: profile.name })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteDialogOpen(false)}>
              {t('common.cancel')}
            </Button>
            <Button
              variant="destructive"
              onClick={handleDeleteConfirm}
              disabled={deleteProfile.isPending}
            >
              {deleteProfile.isPending ? t('profiles.deleteDialog.deleting') : t('common.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
