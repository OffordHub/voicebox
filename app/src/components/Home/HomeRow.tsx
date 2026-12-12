import { Link } from '@tanstack/react-router';
import { AudioLines, Captions, Languages, type LucideIcon, Sparkles, Volume2 } from 'lucide-react';
import { useUIStore } from '@/stores/uiStore';

interface Action {
  id: string;
  label: string;
  hint: string;
  icon: LucideIcon;
  to?: string;
  onClick?: () => void;
}

/** The main page's jump-off row: the five things Vocaloom does. */
export function HomeRow() {
  const openCreate = useUIStore((s) => s.setProfileDialogOpen);
  const actions: Action[] = [
    {
      id: 'clone',
      label: 'Clone',
      hint: 'Make a Persona from a voice',
      icon: Sparkles,
      onClick: () => openCreate(true),
    },
    {
      id: 'speak',
      label: 'Speak',
      hint: 'Type it, hear it in a voice',
      icon: Volume2,
      onClick: () => {
        const el = document.querySelector<HTMLTextAreaElement>('[data-testid="generate-text"]');
        el?.focus();
      },
    },
    {
      id: 'translate',
      label: 'Translate',
      hint: 'Dub a video into another language',
      icon: Languages,
      to: '/translate',
    },
    {
      id: 'transcribe',
      label: 'Transcribe',
      hint: 'Turn speech into text',
      icon: Captions,
      to: '/captures',
    },
    {
      id: 'stories',
      label: 'Stories',
      hint: 'Scenes with several voices',
      icon: AudioLines,
      to: '/stories',
    },
  ];

  const cls =
    'group rounded-2xl border border-border bg-card/40 hover:bg-accent/5 hover:border-accent/40 transition-colors p-3 text-left flex flex-col gap-1.5 min-w-0';
  const body = (a: Action) => (
    <>
      <a.icon className="h-5 w-5 text-accent" />
      <span className="text-sm font-medium">{a.label}</span>
      <span className="text-[11px] leading-tight text-muted-foreground line-clamp-2">{a.hint}</span>
    </>
  );

  return (
    <nav
      className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-2"
      aria-label="What would you like to do?"
      data-testid="home-row"
    >
      {actions.map((a) =>
        a.to ? (
          <Link key={a.id} to={a.to} className={cls}>
            {body(a)}
          </Link>
        ) : (
          <button key={a.id} type="button" onClick={a.onClick} className={cls}>
            {body(a)}
          </button>
        ),
      )}
    </nav>
  );
}
