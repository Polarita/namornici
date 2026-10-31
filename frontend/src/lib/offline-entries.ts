import { entriesApi } from './api';

const KEY = 'offline_log_entries';
type PendingEntry = {
  id: string;
  logbookId: string;
  payload: Record<string, unknown>;
  token: string;
};

function readQueue(): PendingEntry[] {
  const queue = JSON.parse(localStorage.getItem(KEY) || '[]');
  if (!Array.isArray(queue) || queue.some(item => !item ||
    typeof item.logbookId !== 'string' || typeof item.token !== 'string' ||
    !item.payload || typeof item.payload !== 'object' ||
    (item.id !== undefined && typeof item.id !== 'string'))) {
    throw new Error('Neplatná offline fronta; původní data zůstala zachována.');
  }
  // Upgrade the existing localStorage contract before the first await. IDs are
  // stable across retries, including for legacy entries without a local ID.
  let changed = false;
  for (const item of queue) {
    if (!item.id) {
      item.id = crypto.randomUUID();
      changed = true;
    }
  }
  if (changed) localStorage.setItem(KEY, JSON.stringify(queue));
  return queue;
}

export function enqueueOfflineEntry(entry: Omit<PendingEntry, 'id'>): string {
  const queue = readQueue();
  const id = crypto.randomUUID();
  queue.push({ ...entry, id });
  localStorage.setItem(KEY, JSON.stringify(queue));
  return id;
}

let inFlight: Promise<number> | null = null;

// Shared by both page consumers. Single-flight is scoped to this browser tab;
// this is not server idempotency or an exactly-once guarantee across tabs/crashes.
export function syncOfflineEntries(): Promise<number> {
  if (inFlight) return inFlight;
  inFlight = Promise.resolve().then(async () => {
    if (!navigator.onLine) return 0;
    const queue = readQueue();
    const attempted = new Set<string>();
    let sent = 0;
    for (const item of queue) {
      if (attempted.has(item.id)) continue;
      attempted.add(item.id);
      if (!navigator.onLine) break;
      try {
        await entriesApi.create(item.logbookId, item.payload, item.token);
      } catch {
        // Keep the original item (and later items) for retry, including on HTTP
        // denial. No queue content or credentials belong in console output.
        break;
      }
      // Read again: an entry added while HTTP was in flight must not be erased.
      const current = readQueue();
      localStorage.setItem(KEY, JSON.stringify(current.filter(row => row.id !== item.id)));
      sent++;
    }
    return sent;
  }).finally(() => { inFlight = null; });
  return inFlight;
}
