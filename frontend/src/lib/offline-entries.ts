import { entriesApi, ApiError } from './api';

const KEY = 'offline_log_entries';
type PendingEntry = {
  id: string;
  requestKey: string;
  blockedStatus?: number;
  logbookId: string;
  payload: Record<string, unknown>;
  token: string;
};

function readQueue(): PendingEntry[] {
  const queue = JSON.parse(localStorage.getItem(KEY) || '[]');
  if (!Array.isArray(queue) || queue.some(item => !item ||
    typeof item.logbookId !== 'string' || typeof item.token !== 'string' ||
    !item.payload || typeof item.payload !== 'object' ||
    (item.id !== undefined && typeof item.id !== 'string') ||
    (item.requestKey !== undefined && (typeof item.requestKey !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(item.requestKey))))) {
    throw new Error('Neplatná offline fronta; původní data zůstala zachována.');
  }
  // Upgrade the existing localStorage contract before the first await. IDs are
  // stable across retries, including for legacy entries without a local ID.
  let changed = false;
  for (const item of queue) {
    if (!item.requestKey) {
      item.requestKey = crypto.randomUUID();
      changed = true;
    }
    if (!item.id) {
      item.id = crypto.randomUUID();
      changed = true;
    }
  }
  if (changed) localStorage.setItem(KEY, JSON.stringify(queue));
  return queue;
}


function mirrorQueueBestEffort(items: PendingEntry[]): void {
  try {
    if (typeof indexedDB === 'undefined') return;
    const req = indexedDB.open('namornici-logbook-offline', 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains('queue')) {
        db.createObjectStore('queue', { keyPath: 'id' });
      }
      if (!db.objectStoreNames.contains('snapshots')) {
        db.createObjectStore('snapshots');
      }
    };
    req.onsuccess = () => {
      try {
        const db = req.result;
        const tx = db.transaction('queue', 'readwrite');
        const store = tx.objectStore('queue');
        store.clear();
        for (const item of items) store.put(item);
      } catch {
        // Ignore mirror write failures; localStorage remains canonical
      }
    };
  } catch {
    // Ignore environments without IndexedDB
  }
}

export function enqueueOfflineEntry(entry: Omit<PendingEntry, 'id' | 'requestKey' | 'blockedStatus'>): string {
  const queue = readQueue();
  const id = crypto.randomUUID();
  queue.push({ ...entry, id, requestKey: id });
  localStorage.setItem(KEY, JSON.stringify(queue));
  mirrorQueueBestEffort(queue);
  return id;
}

export function blockedEntryCount(): number {
  return readQueue().filter(row => row.blockedStatus).length;
}

export function removePendingEntry(id: string): void {
  const remaining = readQueue().filter(row => row.id !== id);
  localStorage.setItem(KEY, JSON.stringify(remaining));
  mirrorQueueBestEffort(remaining);
}

let inFlight: Promise<number> | null = null;

// Shared by both page consumers. Single-flight is scoped to this browser tab;
// server receipts protect retries carrying the same persisted request key.
export function syncOfflineEntries(): Promise<number> {
  if (inFlight) return inFlight;
  inFlight = Promise.resolve().then(async () => {
    if (!navigator.onLine) return 0;
    const queue = readQueue();
    const attempted = new Set<string>();
    let sent = 0;
    for (const item of queue) {
      if (item.blockedStatus || attempted.has(item.id)) continue;
      attempted.add(item.id);
      if (!navigator.onLine) break;
      try {
        await entriesApi.create(item.logbookId, item.payload, item.token, item.requestKey);
      } catch (error) {
        // Permanent HTTP denials need explicit resolution, never automatic retry.
        // Keep payload/key for recovery; never log credentials or entry content.
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
          const current = readQueue();
          localStorage.setItem(KEY, JSON.stringify(current.map(row =>
            row.id === item.id ? { ...row, blockedStatus: error.status } : row)));
        }
        break;
      }
      // Read again: an entry added while HTTP was in flight must not be erased.
      removePendingEntry(item.id);
      sent++;
    }
    return sent;
  }).finally(() => { inFlight = null; });
  return inFlight;
}
