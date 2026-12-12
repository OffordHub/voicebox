import { useTranslation } from 'react-i18next';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { SAMPLE_STYLES, type SampleStyle } from '@/lib/constants/sampleStyles';
import { cn } from '@/lib/utils/cn';

/** Pick the delivery style a sample was recorded in (Natural, Excited, Silly, Singing…). */
export function SampleStylePicker({
  value,
  onChange,
  compact,
  disabled,
  className,
}: {
  value: string | null | undefined;
  onChange: (style: SampleStyle) => void;
  compact?: boolean;
  disabled?: boolean;
  className?: string;
}) {
  const { t } = useTranslation();
  return (
    <Select
      value={value || 'natural'}
      onValueChange={(v) => onChange(v as SampleStyle)}
      disabled={disabled}
    >
      <SelectTrigger
        className={cn(
          compact ? 'h-7 text-xs rounded-full px-2.5 w-auto gap-1' : 'w-full',
          className,
        )}
        aria-label={t('sampleStyle.label')}
        data-testid="sample-style-picker"
      >
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {SAMPLE_STYLES.map((s) => (
          <SelectItem key={s.value} value={s.value} className={compact ? 'text-xs' : undefined}>
            {s.emoji} {t(`sampleStyle.styles.${s.value}`)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
