import { Info, Mic, Sparkles } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { isProfileCompatibleWithEngine } from '@/components/Generation/EngineModelSelector';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import {
  closestCenter,
  DndContext,
  type DragEndEvent,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { useQueryClient } from '@tanstack/react-query';
import { apiClient } from '@/lib/api/client';
import type { VoiceProfileResponse } from '@/lib/api/types';
import { useProfiles } from '@/lib/hooks/useProfiles';
import { useUIStore } from '@/stores/uiStore';
import { ProfileCard } from './ProfileCard';
import { ProfileForm } from './ProfileForm';

export function ProfileList() {
  const { t } = useTranslation();
  const { data: profiles, isLoading, error } = useProfiles();
  const queryClient = useQueryClient();
  const setDialogOpen = useUIStore((state) => state.setProfileDialogOpen);
  const selectedEngine = useUIStore((state) => state.selectedEngine);
  const selectedProfileId = useUIStore((state) => state.selectedProfileId);
  const cardRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  // Hooks must run before any early return below.
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  // Scroll to the selected profile after engine/sort changes
  useEffect(() => {
    if (!selectedProfileId) return;
    let timeoutId: ReturnType<typeof setTimeout> | null = null;
    const rafId = requestAnimationFrame(() => {
      const el = cardRefs.current.get(selectedProfileId);
      if (!el) return;

      // Temporarily apply scroll-margin so it doesn't land flush at the top
      el.style.scrollMarginTop = '180px';
      el.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
      timeoutId = setTimeout(() => {
        el.style.scrollMarginTop = '';
      }, 500);
    });
    return () => {
      cancelAnimationFrame(rafId);
      if (timeoutId) clearTimeout(timeoutId);
    };
  }, [selectedProfileId, selectedEngine]);

  if (isLoading) {
    return null;
  }

  if (error) {
    return (
      <div className="flex items-center justify-center p-8">
        <div className="text-destructive">
          {t('profiles.list.errorLoading', { message: error.message })}
        </div>
      </div>
    );
  }

  const allProfiles = profiles || [];

  /** Whether a profile is supported by the currently selected engine. */
  const isSupported = (p: (typeof allProfiles)[number]) =>
    isProfileCompatibleWithEngine(p, selectedEngine);

  // Sort so supported profiles come first
  const sortedProfiles = [...allProfiles].sort(
    (a, b) => (isSupported(a) ? 0 : 1) - (isSupported(b) ? 0 : 1),
  );

  const hasUnsupported = sortedProfiles.some((p) => !isSupported(p));

  // Drag to reorder: update the list right away, then save the order.
  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const ids = sortedProfiles.map((p) => p.id);
    const next = arrayMove(ids, ids.indexOf(String(active.id)), ids.indexOf(String(over.id)));
    queryClient.setQueryData<VoiceProfileResponse[]>(['profiles'], (old) =>
      old
        ? (next
            .map((id) => old.find((p) => p.id === id))
            .filter((p) => !!p) as VoiceProfileResponse[])
        : old,
    );
    apiClient
      .reorderProfiles(next)
      .catch(() => queryClient.invalidateQueries({ queryKey: ['profiles'] }));
  }

  return (
    <div className="flex flex-col">
      <div className="shrink-0">
        {allProfiles.length === 0 ? (
          <Card>
            <CardContent className="flex flex-col items-center justify-center py-12">
              <Mic className="h-12 w-12 text-muted-foreground mb-4" />
              <p className="text-muted-foreground mb-4">{t('profiles.list.empty')}</p>
              <Button onClick={() => setDialogOpen(true)}>
                <Sparkles className="mr-2 h-4 w-4" />
                {t('profiles.list.createVoice')}
              </Button>
            </CardContent>
          </Card>
        ) : (
          <div className="flex flex-col gap-3 p-1 pb-1 lg:pb-[150px]">
            <DndContext
              sensors={sensors}
              collisionDetection={closestCenter}
              onDragEnd={handleDragEnd}
            >
              <SortableContext
                items={sortedProfiles.map((p) => p.id)}
                strategy={verticalListSortingStrategy}
              >
                {sortedProfiles.map((profile) => (
                  <SortableProfile key={profile.id} id={profile.id}>
                    {(dragHandle) => (
                      <div
                        className="w-full min-w-0"
                        ref={(el) => {
                          if (el) cardRefs.current.set(profile.id, el);
                          else cardRefs.current.delete(profile.id);
                        }}
                      >
                        <ProfileCard
                          profile={profile}
                          disabled={!isSupported(profile)}
                          dragHandle={dragHandle}
                        />
                      </div>
                    )}
                  </SortableProfile>
                ))}
              </SortableContext>
            </DndContext>
            {hasUnsupported && (
              <div className="col-span-full flex items-center gap-2 text-xs text-muted-foreground py-2">
                <Info className="h-3.5 w-3.5 shrink-0" />
                <span>{t('profiles.list.unsupportedNote')}</span>
              </div>
            )}
          </div>
        )}
      </div>

      <ProfileForm />
    </div>
  );
}

export type DragHandleProps = ReturnType<typeof useSortable>['listeners'] &
  ReturnType<typeof useSortable>['attributes'];

/** One draggable Persona row; hands the drag-handle props to its child. */
function SortableProfile({
  id,
  children,
}: {
  id: string;
  children: (dragHandle: DragHandleProps) => React.ReactNode;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id,
  });
  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={isDragging ? 'z-10 opacity-80' : undefined}
    >
      {children({ ...attributes, ...listeners } as DragHandleProps)}
    </div>
  );
}
