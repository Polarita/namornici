'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import Navbar from '@/components/Navbar';
import { vesselsApi, logbooksApi, mediaApi, MediaItem, ApiError } from '@/lib/api';
import { formatCoords } from '@/lib/units';
import { resizeImagePreservingExif } from '@/lib/image-resize';
import {
  consumeSharedInbox,
  enqueueOfflineMedia,
  listOfflineMedia,
  QueuedMediaItem,
  removeOfflineMedia,
  syncOfflineMedia,
} from '@/lib/offline-media';

interface Vessel {
  id: string;
  name: string;
}

interface Logbook {
  id: string;
  title: string;
  vessel_id: string;
  status: string;
}

interface PairedUpload {
  mediaFile: File;
  srtFile: File | null;
}

function formatDuration(sec?: number | null): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec <= 0) return '';
  const total = Math.round(sec);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function stemOf(name: string): string {
  return name.replace(/\.[^.]+$/, '').toLowerCase();
}

function pairFilesWithSrt(fileList: File[]): PairedUpload[] {
  const srts = new Map<string, File>();
  const media: File[] = [];
  for (const f of fileList) {
    if (f.name.toLowerCase().endsWith('.srt')) {
      srts.set(stemOf(f.name), f);
    } else {
      media.push(f);
    }
  }
  return media.map((f) => ({
    mediaFile: f,
    srtFile: srts.get(stemOf(f.name)) || null,
  }));
}

function gpsSourceLabel(src?: string | null): string | null {
  switch (src) {
    case 'exif': return 'EXIF';
    case 'iso6709': return 'ISO 6709';
    case 'dji_srt': return 'DJI .SRT';
    case 'gopro_gpmf': return 'GoPro GPMF';
    case 'track_interpolated': return 'Dle trasy';
    default: return null;
  }
}

export default function GalleryPage() {
  const [mounted, setMounted] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [vessels, setVessels] = useState<Vessel[]>([]);
  const [logbooks, setLogbooks] = useState<Logbook[]>([]);
  const [selectedVesselId, setSelectedVesselId] = useState('');
  const [selectedLogbookId, setSelectedLogbookId] = useState('');
  const [items, setItems] = useState<MediaItem[]>([]);
  const [thumbUrls, setThumbUrls] = useState<Record<string, string>>({});
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);
  const [lightboxItem, setLightboxItem] = useState<MediaItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<string | null>(null);
  const [syncingQueue, setSyncingQueue] = useState(false);
  const [queuedItems, setQueuedItems] = useState<QueuedMediaItem[]>([]);
  const [describingId, setDescribingId] = useState<string | null>(null);
  const [caption, setCaption] = useState('');
  const [autoCaption, setAutoCaption] = useState(true);
  const [resizePhotos, setResizePhotos] = useState(true);
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const blobUrlsRef = useRef<string[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const revokeAllBlobs = () => {
    blobUrlsRef.current.forEach((u) => URL.revokeObjectURL(u));
    blobUrlsRef.current = [];
  };

  const refreshQueue = useCallback(async () => {
    const q = await listOfflineMedia();
    setQueuedItems(q);
  }, []);

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
    void refreshQueue();
    // Pick up any files dropped via Web Share Target
    void consumeSharedInbox().then((sharedFiles) => {
      if (sharedFiles.length > 0) {
        setSelectedFiles((prev) => [...prev, ...sharedFiles]);
        setNotice(`Přijato ${sharedFiles.length} sdílených souborů z telefonu. Vyberte deník a klikněte na „Nahrát vybrané“.`);
      }
    });
    return () => revokeAllBlobs();
  }, [refreshQueue]);

  useEffect(() => {
    if (!mounted || !token) {
      if (mounted) setLoading(false);
      return;
    }
    vesselsApi.list(token)
      .then((list: Vessel[]) => {
        setVessels(list);
        const saved = localStorage.getItem('selectedVesselId');
        const chosen = list.find((v) => v.id === saved) || list[0];
        if (chosen) setSelectedVesselId(chosen.id);
        else setLoading(false);
      })
      .catch((err: any) => {
        setError(err?.message || 'Nepodařilo se načíst plavidla.');
        setLoading(false);
      });
  }, [mounted, token]);

  useEffect(() => {
    if (!token || !selectedVesselId) return;
    logbooksApi.list(token, selectedVesselId)
      .then((list: Logbook[]) => {
        setLogbooks(list);
        const saved = localStorage.getItem('selectedLogbookId');
        const chosen = list.find((l) => l.id === saved) || list[0];
        if (chosen) setSelectedLogbookId(chosen.id);
        else {
          setSelectedLogbookId('');
          setItems([]);
          setLoading(false);
        }
      })
      .catch((err: any) => {
        setError(err?.message || 'Nepodařilo se načíst deníky.');
        setLoading(false);
      });
  }, [token, selectedVesselId]);

  const loadGallery = useCallback(async (lbId: string) => {
    if (!token || !lbId) return;
    setLoading(true);
    setError(null);
    try {
      const list = await mediaApi.list(lbId, token);
      revokeAllBlobs();
      setThumbUrls({});
      setItems(list);
      const nextThumbs: Record<string, string> = {};
      await Promise.all(
        list.map(async (item) => {
          try {
            const url = await mediaApi.fetchBlobUrl(item.thumbnail_url || item.url, token);
            blobUrlsRef.current.push(url);
            nextThumbs[item.id] = url;
          } catch {
            // Skip failed thumbnail fetch
          }
        }),
      );
      setThumbUrls(nextThumbs);
    } catch (err: any) {
      setError(err?.message || 'Nepodařilo se načíst fotogalerii.');
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    if (selectedLogbookId && token) {
      void loadGallery(selectedLogbookId);
    }
  }, [selectedLogbookId, token, loadGallery]);

  const handleSyncQueue = useCallback(async () => {
    if (!token) return;
    setSyncingQueue(true);
    setError(null);
    try {
      const res = await syncOfflineMedia(token, (done, total, name) => {
        setUploadProgress(name ? `Synchronizuji frontu (${done + 1}/${total}): ${name}` : null);
      });
      await refreshQueue();
      if (res.uploaded.length > 0 && selectedLogbookId) {
        await loadGallery(selectedLogbookId);
        setNotice(`Offline fronta synchronizována: odesláno ${res.uploaded.length} médií.`);
      }
      if (res.failed > 0) {
        setError(`${res.failed} položek ve frontě se nepodařilo odeslat (zůstaly bezpečně uloženy).`);
      }
    } finally {
      setSyncingQueue(false);
      setUploadProgress(null);
    }
  }, [token, selectedLogbookId, loadGallery, refreshQueue]);

  // Auto-sync offline media queue when coming back online
  useEffect(() => {
    if (!token) return;
    const onOnline = () => void handleSyncQueue();
    window.addEventListener('online', onOnline);
    return () => window.removeEventListener('online', onOnline);
  }, [token, handleSyncQueue]);

  const addPickedFiles = (files: FileList | File[]) => {
    const incoming = Array.from(files);
    if (incoming.length === 0) return;
    setSelectedFiles((prev) => [...prev, ...incoming]);
  };

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !selectedLogbookId || selectedFiles.length === 0) return;
    setUploading(true);
    setError(null);
    setNotice(null);

    const paired = pairFilesWithSrt(selectedFiles);
    if (paired.length === 0) {
      setError('Vyberte alespoň jednu fotku nebo video (soubory .SRT se automaticky spárují podle jména).');
      setUploading(false);
      return;
    }

    let okCount = 0;
    let queuedCount = 0;
    let totalSavedBytes = 0;
    const errors: string[] = [];

    try {
      for (let i = 0; i < paired.length; i += 1) {
        const { mediaFile, srtFile } = paired[i];
        setUploadProgress(`Zpracovávám ${i + 1}/${paired.length}: ${mediaFile.name}`);

        let uploadFile = mediaFile;
        if (resizePhotos && !mediaFile.name.toLowerCase().match(/\.(mp4|mov|webm)$/)) {
          const r = await resizeImagePreservingExif(mediaFile, 1600, 0.84);
          uploadFile = r.file;
          if (r.resized && r.originalBytes > r.finalBytes) {
            totalSavedBytes += r.originalBytes - r.finalBytes;
          }
        }

        const takenAtHint = mediaFile.lastModified
          ? new Date(mediaFile.lastModified).toISOString()
          : null;
        const singleCaption = paired.length === 1 ? caption.trim() : '';

        if (typeof navigator !== 'undefined' && !navigator.onLine) {
          await enqueueOfflineMedia({
            logbookId: selectedLogbookId,
            file: uploadFile,
            srtFile,
            caption: singleCaption,
            autoCaption: autoCaption && !singleCaption,
            takenAtHint,
          });
          queuedCount += 1;
          continue;
        }

        try {
          const fd = new FormData();
          fd.append('file', uploadFile);
          fd.append('logbook_id', selectedLogbookId);
          if (singleCaption) fd.append('caption', singleCaption);
          fd.append('auto_caption', autoCaption && !singleCaption ? 'true' : 'false');
          if (takenAtHint) fd.append('taken_at_hint', takenAtHint);
          if (srtFile) fd.append('srt_file', srtFile);
          await mediaApi.upload(fd, token);
          okCount += 1;
        } catch (err: any) {
          if (!(err instanceof ApiError)) {
            await enqueueOfflineMedia({
              logbookId: selectedLogbookId,
              file: uploadFile,
              srtFile,
              caption: singleCaption,
              autoCaption: autoCaption && !singleCaption,
              takenAtHint,
            });
            queuedCount += 1;
          } else {
            errors.push(`${mediaFile.name}: ${err.message}`);
          }
        }
      }

      setSelectedFiles([]);
      setCaption('');
      if (fileInputRef.current) fileInputRef.current.value = '';
      await refreshQueue();
      if (okCount > 0) await loadGallery(selectedLogbookId);

      const parts: string[] = [];
      if (okCount > 0) parts.push(`Nahráno ${okCount} médií`);
      if (queuedCount > 0) parts.push(`uloženo ${queuedCount} do offline fronty (odešlou se po obnovení signálu)`);
      if (totalSavedBytes > 0) parts.push(`ušetřeno ${formatBytes(totalSavedBytes)} dat díky zmenšení`);
      if (parts.length > 0) setNotice(`${parts.join(' · ')}.`);
      if (errors.length > 0) setError(errors.join(' | '));
    } finally {
      setUploading(false);
      setUploadProgress(null);
    }
  };

  const handleDescribe = async (item: MediaItem) => {
    if (!token) return;
    setDescribingId(item.id);
    setError(null);
    try {
      const updated = await mediaApi.describe(item.id, token);
      setItems((prev) => prev.map((x) => (x.id === item.id ? updated : x)));
      setNotice('✨ Njořðr AI aktualizoval popisek média.');
    } catch (err: any) {
      setError(err?.message || 'Generování AI popisku selhalo.');
    } finally {
      setDescribingId(null);
    }
  };

  const handleOpenLightbox = async (item: MediaItem) => {
    if (!token) return;
    setLightboxItem(item);
    try {
      const fullUrl = await mediaApi.fetchBlobUrl(item.url, token);
      blobUrlsRef.current.push(fullUrl);
      setLightboxUrl(fullUrl);
    } catch {
      setLightboxUrl(thumbUrls[item.id] || null);
    }
  };

  const handleDelete = async (item: MediaItem) => {
    if (!token || !confirm(`Opravdu smazat ${item.type === 'video' ? 'toto video' : 'tuto fotografii'}?`)) return;
    setError(null);
    try {
      await mediaApi.delete(item.id, token);
      setItems((prev) => prev.filter((x) => x.id !== item.id));
    } catch (err: any) {
      setError(err?.message || 'Chyba při mazání média.');
    }
  };

  const pairedPreview = pairFilesWithSrt(selectedFiles);

  if (!mounted) return <div className="min-h-screen bg-slate-900" />;

  if (!token) {
    return (
      <div className="min-h-screen bg-slate-900 text-slate-100 flex flex-col">
        <Navbar />
        <main className="flex-1 flex flex-col items-center justify-center p-6 gap-4 text-center">
          <p className="text-slate-300">Pro zobrazení galerie se musíte přihlásit.</p>
          <Link href="/login" className="px-5 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-sm font-medium transition">
            Přihlásit se
          </Link>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      <Navbar />
      <main className="flex-1 max-w-6xl w-full mx-auto p-4 sm:p-6 space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-slate-800 pb-4">
          <div>
            <h1 className="text-2xl font-bold text-white flex items-center gap-2">📸 Fotky &amp; videa plavby</h1>
            <p className="text-xs text-slate-400 mt-1">
              Hromadný upload &amp; Drag &amp; Drop · zmenšení se zachováním EXIF GPS · DJI <code>.SRT</code> &amp; GoPro <code>GPMF</code> · doplnění polohy dle trasy · offline fronta.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={selectedVesselId}
              onChange={(e) => setSelectedVesselId(e.target.value)}
              className="bg-slate-800 border border-slate-700 rounded-lg px-3 py-1.5 text-sm text-slate-100"
            >
              {vessels.map((v) => <option key={v.id} value={v.id}>⛵ {v.name}</option>)}
            </select>
            <select
              value={selectedLogbookId}
              onChange={(e) => setSelectedLogbookId(e.target.value)}
              className="bg-slate-800 border border-slate-700 rounded-lg px-3 py-1.5 text-sm text-slate-100"
            >
              {logbooks.map((l) => <option key={l.id} value={l.id}>📖 {l.title}</option>)}
            </select>
          </div>
        </div>

        {/* Offline queue banner */}
        {queuedItems.length > 0 && (
          <div className="bg-amber-950/60 border border-amber-600/60 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="space-y-1">
              <div className="font-bold text-amber-200">
                📶 Offline fronta médií: čeká {queuedItems.length} položek na odeslání
              </div>
              <div className="text-amber-100/80">
                Soubory jsou bezpečně uloženy v prohlížeči (IndexedDB) a odešlou se automaticky po připojení k internetu.
              </div>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleSyncQueue()}
                disabled={syncingQueue}
                className="px-3 py-1.5 bg-amber-600 hover:bg-amber-500 disabled:bg-slate-700 text-white rounded-lg font-semibold"
              >
                {syncingQueue ? 'Odesílám…' : '🔄 Synchronizovat frontu'}
              </button>
              <button
                type="button"
                onClick={async () => {
                  if (!confirm('Opravdu vymazat všechny neodeslané soubory z offline fronty?')) return;
                  for (const q of queuedItems) await removeOfflineMedia(q.id);
                  await refreshQueue();
                }}
                className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-lg font-semibold"
              >
                Vyčistit
              </button>
            </div>
          </div>
        )}

        {error && <div role="alert" className="p-3 bg-red-950/70 border border-red-700 rounded-lg text-red-200 text-xs">{error}</div>}
        {notice && <div className="p-3 bg-emerald-950/70 border border-emerald-700 rounded-lg text-emerald-200 text-xs">{notice}</div>}
        {uploadProgress && (
          <div className="p-3 bg-blue-950/60 border border-blue-600/60 rounded-lg text-blue-200 text-xs font-mono">
            ⏳ {uploadProgress}
          </div>
        )}

        {/* Multi-file Drag & Drop Upload Form */}
        <form onSubmit={handleUpload} className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
          <div
            onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              if (e.dataTransfer?.files?.length) addPickedFiles(e.dataTransfer.files);
            }}
            onClick={() => fileInputRef.current?.click()}
            className={`border-2 border-dashed rounded-xl p-5 text-center cursor-pointer transition ${
              dragActive
                ? 'border-cyan-400 bg-cyan-950/30'
                : 'border-slate-700 bg-slate-950/50 hover:border-slate-500'
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm,.srt"
              onChange={(e) => e.target.files && addPickedFiles(e.target.files)}
              className="hidden"
            />
            <div className="text-2xl mb-1">📥</div>
            <p className="text-sm font-semibold text-slate-100">
              Přetáhněte sem fotky, videa i DJI <code>.SRT</code> soubory (nebo klikněte)
            </p>
            <p className="text-[11px] text-slate-400 mt-1">
              JPEG/PNG/WEBP (max 15 MB) · MP4/MOV/WEBM (max 50 MB) · DJI .SRT se automaticky spáruje podle názvu
            </p>
          </div>

          {selectedFiles.length > 0 && (
            <div className="bg-slate-950/60 border border-slate-800 rounded-xl p-3 space-y-2">
              <div className="flex items-center justify-between text-xs">
                <span className="font-semibold text-slate-200">
                  Vybráno {pairedPreview.length} médií ({selectedFiles.length} souborů celkem)
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedFiles([]);
                    if (fileInputRef.current) fileInputRef.current.value = '';
                  }}
                  className="text-slate-400 hover:text-red-300 text-[11px]"
                >
                  Zrušit výběr
                </button>
              </div>
              <div className="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto">
                {pairedPreview.map(({ mediaFile, srtFile }, idx) => (
                  <span
                    key={`${mediaFile.name}-${idx}`}
                    className="px-2 py-1 rounded bg-slate-800 border border-slate-700 text-[10px] font-mono text-slate-200"
                  >
                    {mediaFile.name} ({formatBytes(mediaFile.size)})
                    {srtFile ? ' + .SRT' : ''}
                  </span>
                ))}
              </div>
            </div>
          )}

          <div className="flex flex-col md:flex-row items-stretch md:items-end gap-3">
            <div className="flex-1 min-w-0">
              <label className="block text-xs text-slate-400 mb-1">
                Popisek {pairedPreview.length > 1 ? '(pro hromadný upload se použije AI / automat)' : '(volitelný)'}
              </label>
              <input
                type="text"
                value={caption}
                onChange={(e) => setCaption(e.target.value)}
                disabled={pairedPreview.length > 1}
                placeholder="Např. Západ slunce v zátoce Sivota"
                maxLength={255}
                className="w-full px-3 py-1.5 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 disabled:opacity-50"
              />
            </div>
            <button
              type="submit"
              disabled={uploading || selectedFiles.length === 0 || !selectedLogbookId}
              className="px-5 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-700 text-white rounded-lg text-sm font-semibold transition shrink-0"
            >
              {uploading ? 'Nahrávám…' : `+ Nahrát vybrané (${pairedPreview.length})`}
            </button>
          </div>

          <div className="flex flex-wrap gap-x-5 gap-y-2 text-xs text-slate-300">
            <label className="inline-flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={resizePhotos}
                onChange={(e) => setResizePhotos(e.target.checked)}
                className="rounded bg-slate-800 border-slate-600 text-cyan-500"
              />
              🗜️ Zmenšit fotky v prohlížeči (max 1600 px, <strong>zachová EXIF GPS</strong>)
            </label>
            <label className="inline-flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={autoCaption}
                onChange={(e) => setAutoCaption(e.target.checked)}
                className="rounded bg-slate-800 border-slate-600 text-blue-600"
              />
              ✨ Vygenerovat popisek pomocí Njořðr AI
            </label>
          </div>
        </form>

        {/* Grid */}
        {loading ? (
          <p className="text-center text-slate-400 py-12 text-sm">Načítám galerii...</p>
        ) : items.length === 0 ? (
          <div className="text-center py-16 bg-slate-900/50 border border-slate-800 rounded-2xl">
            <p className="text-3xl mb-2">📷</p>
            <p className="text-sm text-slate-300">Zatím žádné fotografie ani videa v tomto deníku.</p>
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {items.map((item) => {
              const isVideo = item.type === 'video';
              const durTxt = isVideo ? formatDuration(item.duration_s) : '';
              const srcBadge = gpsSourceLabel(item.gps_source);
              return (
                <div key={item.id} className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden flex flex-col">
                  <button
                    type="button"
                    onClick={() => void handleOpenLightbox(item)}
                    className="aspect-[4/3] bg-slate-950 overflow-hidden block w-full relative"
                  >
                    {thumbUrls[item.id] ? (
                      <img src={thumbUrls[item.id]} alt={item.caption || (isVideo ? 'Video z plavby' : 'Fotografie z plavby')} className="w-full h-full object-cover hover:scale-105 transition" />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-slate-600 text-3xl">
                        {isVideo ? '🎬' : '🖼️'}
                      </div>
                    )}
                    {isVideo && (
                      <span className="absolute top-2 left-2 px-2 py-0.5 rounded-full bg-black/75 border border-white/20 text-[11px] font-mono text-white">
                        🎬 {durTxt || 'VIDEO'}
                      </span>
                    )}
                    {item.ai_captioned && (
                      <span className="absolute top-2 right-2 px-2 py-0.5 rounded-full bg-indigo-950/90 border border-indigo-500/50 text-[10px] font-semibold text-indigo-200">
                        ✨ AI
                      </span>
                    )}
                  </button>
                  <div className="p-3 space-y-1.5 flex-1 flex flex-col justify-between text-xs">
                    <div className="space-y-1">
                      <p className="font-semibold text-slate-100 line-clamp-2">
                        {item.caption || (isVideo ? 'Video z plavby' : 'Fotografie z plavby')}
                      </p>
                      {item.gps_latitude !== null && item.gps_longitude !== null && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-[11px] text-emerald-400">
                            📍 {formatCoords(item.gps_latitude, item.gps_longitude, 4)}
                          </span>
                          {srcBadge && (
                            <span className="px-1.5 py-0.5 rounded bg-emerald-950/70 border border-emerald-700/50 text-[9px] font-mono text-emerald-200">
                              {srcBadge}
                            </span>
                          )}
                          {typeof item.altitude_m === 'number' && (
                            <span className="px-1.5 py-0.5 rounded bg-sky-950/70 border border-sky-700/50 text-[9px] font-mono text-sky-200">
                              {Math.round(item.altitude_m)} m
                            </span>
                          )}
                        </div>
                      )}
                      {item.taken_at && (
                        <p className="text-[11px] text-slate-400">🕒 {new Date(item.taken_at).toLocaleString('cs-CZ')}</p>
                      )}
                      {item.camera && <p className="text-[11px] text-slate-500">📷 {item.camera}</p>}
                    </div>
                    <div className="flex items-center justify-between pt-2 border-t border-slate-800">
                      <button
                        type="button"
                        onClick={() => void handleDescribe(item)}
                        disabled={describingId === item.id}
                        className="text-indigo-300 hover:text-indigo-200 disabled:opacity-50 text-[11px] font-medium"
                      >
                        {describingId === item.id ? 'Generuji…' : '✨ AI popis'}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDelete(item)}
                        className="text-red-400 hover:text-red-300 text-[11px] font-medium"
                      >
                        Smazat
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </main>

      {lightboxUrl && (
        <div
          className="fixed inset-0 bg-black/90 z-50 flex items-center justify-center p-4"
          onClick={() => { setLightboxUrl(null); setLightboxItem(null); }}
        >
          <div className="max-w-4xl max-h-[90vh] flex flex-col items-center gap-2" onClick={(e) => e.stopPropagation()}>
            {lightboxItem?.type === 'video' ? (
              <video src={lightboxUrl} controls playsInline className="max-h-[80vh] max-w-full rounded-lg shadow-2xl bg-black" />
            ) : (
              <img src={lightboxUrl} alt={lightboxItem?.caption || 'Fotografie'} className="max-h-[80vh] w-auto rounded-lg shadow-2xl" />
            )}
            <div className="flex items-center gap-4 text-xs text-slate-200">
              <span>{lightboxItem?.caption || ''}</span>
              <button
                type="button"
                onClick={() => { setLightboxUrl(null); setLightboxItem(null); }}
                className="px-3 py-1 bg-slate-700 hover:bg-slate-600 rounded"
              >
                Zavřít
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
