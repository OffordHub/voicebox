import { Link } from '@tanstack/react-router';
import { Check, Settings } from 'lucide-react';
import { useState } from 'react';

const NAME_KEY = 'vocaloom.accountName';

function readName(): string {
  try {
    return localStorage.getItem(NAME_KEY) || 'Account Name';
  } catch {
    return 'Account Name';
  }
}

/** App header: Vocaloom on the left, the account and settings on the right. */
export function TopBar() {
  const [name, setName] = useState(readName);
  const [editing, setEditing] = useState(false);

  const save = (value: string) => {
    const v = value.trim() || 'Account Name';
    setName(v);
    setEditing(false);
    try {
      localStorage.setItem(NAME_KEY, v);
    } catch {
      /* private window: keep it for this session only */
    }
  };

  return (
    <header className="flex items-center justify-between h-14 shrink-0 gap-4" data-testid="top-bar">
      <Link to="/" className="flex items-baseline gap-2 min-w-0">
        <span className="text-xl font-semibold tracking-tight">
          Voca<span className="text-accent">loom</span>
        </span>
        <span className="hidden sm:inline text-xs text-muted-foreground truncate">
          voice & conversation studio
        </span>
      </Link>
      <div className="flex items-center gap-1">
        {editing ? (
          <form
            className="flex items-center gap-1"
            onSubmit={(e) => {
              e.preventDefault();
              save(new FormData(e.currentTarget).get('name') as string);
            }}
          >
            <input
              name="name"
              defaultValue={name}
              // biome-ignore lint/a11y/noAutofocus: opened by an explicit click
              autoFocus
              onBlur={(e) => save(e.target.value)}
              className="h-8 w-40 rounded-md border border-border bg-background px-2 text-sm"
              aria-label="Account name"
            />
            <button type="submit" className="p-1.5 rounded-md hover:bg-muted" aria-label="Save">
              <Check className="h-4 w-4" />
            </button>
          </form>
        ) : (
          <button
            type="button"
            onClick={() => setEditing(true)}
            className="flex items-center gap-2 rounded-full pl-1 pr-3 py-1 hover:bg-muted/60 text-sm"
            title="Click to change your name"
            data-testid="account-name"
          >
            <span className="h-7 w-7 rounded-full bg-accent/20 text-accent flex items-center justify-center text-xs font-semibold">
              {name
                .split(/\s+/)
                .map((w) => w[0])
                .join('')
                .slice(0, 2)
                .toUpperCase()}
            </span>
            <span className="max-w-[10rem] truncate">{name}</span>
          </button>
        )}
        <Link
          to="/settings"
          className="p-2 rounded-full hover:bg-muted/60"
          aria-label="Settings"
          data-testid="top-settings"
        >
          <Settings className="h-5 w-5" />
        </Link>
      </div>
    </header>
  );
}
