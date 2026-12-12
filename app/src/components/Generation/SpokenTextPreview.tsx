import { motion } from 'framer-motion';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { apiClient } from '@/lib/api/client';

const DEBOUNCE_MS = 400;

/**
 * Shows how the backend will actually speak the text once numbers, money,
 * dates, times and abbreviations are spelled out. Renders nothing when the
 * setting is off, the language isn't English, or nothing would change.
 */
export function SpokenTextPreview({
  text,
  language,
  enabled,
}: {
  text: string;
  language: string;
  enabled: boolean;
}) {
  const { t } = useTranslation();
  const [spoken, setSpoken] = useState<string | null>(null);

  const active = enabled && !!text.trim() && (language || 'en').toLowerCase().startsWith('en');

  useEffect(() => {
    if (!active) {
      setSpoken(null);
      return;
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      apiClient
        .normalizeText(text, language)
        .then((res) => {
          if (!cancelled) setSpoken(res.changed ? res.text : null);
        })
        .catch(() => {
          if (!cancelled) setSpoken(null);
        });
    }, DEBOUNCE_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [active, text, language]);

  if (!active || !spoken) return null;

  return (
    <motion.p
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="mt-1 px-3 text-xs text-muted-foreground leading-relaxed"
      data-testid="spoken-text-preview"
    >
      <span className="font-medium text-foreground/70">{t('generation.spokenAs')}</span> {spoken}
    </motion.p>
  );
}
