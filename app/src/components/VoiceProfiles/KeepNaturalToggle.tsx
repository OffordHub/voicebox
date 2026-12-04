import { useTranslation } from 'react-i18next';
import { Checkbox } from '@/components/ui/checkbox';

/** "Keep my natural pauses" for sample preparation; re-prepares the current recording on change. */
export function KeepNaturalToggle({
  checked,
  onChange,
  id,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  id: string;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex items-start gap-2">
      <Checkbox id={id} checked={checked} onCheckedChange={(v) => onChange(v === true)} />
      <label htmlFor={id} className="text-sm leading-tight">
        {t('samplePrep.keepNatural')}
        <span className="block text-xs text-muted-foreground">
          {t('samplePrep.keepNaturalHint')}
        </span>
      </label>
    </div>
  );
}
