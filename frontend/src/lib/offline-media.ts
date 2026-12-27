import { mediaApi, ApiError, MediaItem } from './api';

const DB_NAME = 'namornici-logbook-media-queue';
const DB_VERSION = 1;
const QUEUE_STORE = 'media_queue';
const SHARE_STORE = 'share_inbox';

export interface QueuedMediaItem {
  id: string;
  logbookId: string;
  fileName: string;
  fileType: string;
  fileBlob: Blob;
  srtFileName?: string | null;
  srtBlob?: Blob | null;
  caption?: string;
  autoCaption: boolean;
  takenAtHint?: string | null;
  createdAt: number;
  lastError?: string | null;
  blockedStatus?: number | null;
}

function openMediaDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('IndexedDB není dostupné.'));
      return;
    }
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(QUEUE_STORE)) {
        db.createObjectStore(QUEUE_STORE, { keyPath: 'id' });
      }
      if (!db.objectStoreNames.contains(SHARE_STORE)) {
        db.createObjectStore(SHARE_STORE, { keyPath: 'id' });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error('Chyba při otevírání IndexedDB.'));
  });
}

export async function enqueueOfflineMedia(params: {
  logbookId: string;
  file: File;
  srtFile?: File | null;
  caption?: string;
  autoCaption?: boolean;
  takenAtHint?: string | null;
}): Promise<string> {
  const db = await openMediaDb();
  const id = crypto.randomUUID();
  const item: QueuedMediaItem = {
    id,
    logbookId: params.logbookId,
    fileName: params.file.name,
    fileType: params.file.type || 'application/octet-stream',
    fileBlob: params.file,
    srtFileName: params.srtFile?.name || null,
    srtBlob: params.srtFile || null,
    caption: params.caption || '',
    autoCaption: Boolean(params.autoCaption),
    takenAtHint: params.takenAtHint || null,
    createdAt: Date.now(),
    lastError: null,
    blockedStatus: null,
  };
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(QUEUE_STORE, 'readwrite');
    tx.objectStore(QUEUE_STORE).put(item);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();
  return id;
}

export async function listOfflineMedia(logbookId?: string): Promise<QueuedMediaItem[]> {
  try {
    const db = await openMediaDb();
    const items = await new Promise<QueuedMediaItem[]>((resolve, reject) => {
      const tx = db.transaction(QUEUE_STORE, 'readonly');
      const req = tx.objectStore(QUEUE_STORE).getAll();
      req.onsuccess = () => resolve((req.result || []) as QueuedMediaItem[]);
      req.onerror = () => reject(req.error);
    });
    db.close();
    const sorted = items.sort((a, b) => a.createdAt - b.createdAt);
    return logbookId ? sorted.filter((x) => x.logbookId === logbookId) : sorted;
  } catch {
    return [];
  }
}

export async function removeOfflineMedia(id: string): Promise<void> {
  const db = await openMediaDb();
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(QUEUE_STORE, 'readwrite');
    tx.objectStore(QUEUE_STORE).delete(id);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

async function markOfflineMediaError(id: string, errMsg: string, blockedStatus?: number): Promise<void> {
  const db = await openMediaDb();
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(QUEUE_STORE, 'readwrite');
    const store = tx.objectStore(QUEUE_STORE);
    const getReq = store.get(id);
    getReq.onsuccess = () => {
      const row = getReq.result as QueuedMediaItem | undefined;
      if (row) {
        row.lastError = errMsg;
        if (blockedStatus !== undefined) row.blockedStatus = blockedStatus;
        store.put(row);
      }
    };
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

let mediaSyncInFlight: Promise<{ uploaded: MediaItem[]; failed: number }> | null = null;

export function syncOfflineMedia(
  token: string,
  onProgress?: (done: number, total: number, fileName: string) => void,
): Promise<{ uploaded: MediaItem[]; failed: number }> {
  if (mediaSyncInFlight) return mediaSyncInFlight;
  mediaSyncInFlight = (async () => {
    if (typeof navigator !== 'undefined' && !navigator.onLine) {
      return { uploaded: [], failed: 0 };
    }
    const queue = (await listOfflineMedia()).filter((x) => !x.blockedStatus);
    const uploaded: MediaItem[] = [];
    let failed = 0;
    for (let i = 0; i < queue.length; i += 1) {
      const item = queue[i];
      if (typeof navigator !== 'undefined' && !navigator.onLine) break;
      onProgress?.(i, queue.length, item.fileName);
      try {
        const fd = new FormData();
        fd.append('file', new File([item.fileBlob], item.fileName, { type: item.fileType }));
        fd.append('logbook_id', item.logbookId);
        if (item.caption && item.caption.trim()) fd.append('caption', item.caption.trim());
        fd.append('auto_caption', item.autoCaption && !item.caption?.trim() ? 'true' : 'false');
        if (item.takenAtHint) fd.append('taken_at_hint', item.takenAtHint);
        if (item.srtBlob && item.srtFileName) {
          fd.append('srt_file', new File([item.srtBlob], item.srtFileName, { type: 'text/plain' }));
        }
        const saved = await mediaApi.upload(fd, token);
        uploaded.push(saved);
        await removeOfflineMedia(item.id);
      } catch (err: any) {
        failed += 1;
        if (err instanceof ApiError && err.status >= 400 && err.status < 500) {
          await markOfflineMediaError(item.id, err.message || `HTTP ${err.status}`, err.status);
        } else {
          await markOfflineMediaError(item.id, err?.message || 'Chyba spojení');
          break;
        }
      }
    }
    onProgress?.(queue.length, queue.length, '');
    return { uploaded, failed };
  })().finally(() => {
    mediaSyncInFlight = null;
  });
  return mediaSyncInFlight;
}

export async function consumeSharedInbox(): Promise<File[]> {
  try {
    const db = await openMediaDb();
    const rows = await new Promise<Array<{ id: string; name: string; type: string; blob: Blob }>>((resolve, reject) => {
      const tx = db.transaction(SHARE_STORE, 'readonly');
      const req = tx.objectStore(SHARE_STORE).getAll();
      req.onsuccess = () => resolve((req.result || []) as any[]);
      req.onerror = () => reject(req.error);
    });
    if (rows.length > 0) {
      await new Promise<void>((resolve, reject) => {
        const tx = db.transaction(SHARE_STORE, 'readwrite');
        tx.objectStore(SHARE_STORE).clear();
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
    }
    db.close();
    return rows.map((r) => new File([r.blob], r.name || 'shared-media.jpg', { type: r.type || 'image/jpeg' }));
  } catch {
    return [];
  }
}
