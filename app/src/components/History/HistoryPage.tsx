import { HistoryTable } from '@/components/History/HistoryTable';

/** Every generated clip, moved off the main page so it can be a jump-off point. */
export function HistoryPage() {
  return (
    <div className="flex flex-col h-full min-h-0 overflow-hidden max-w-4xl w-full">
      <HistoryTable />
    </div>
  );
}
