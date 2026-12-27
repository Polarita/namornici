'use client';

import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import Navbar from '@/components/Navbar';
import { vesselsApi, logbooksApi, mediaApi, MediaItem } from '@/lib/api';
import { formatCoords } from '@/lib/units';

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

function formatDuration(sec?: number | null): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec <= 0) return '';
  const total = Math.round(sec);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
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
  const [describingId, setDescribingId] = useState<string | null>(null);
  const [caption, setCaption] = useState('');
  const [autoCaption, setAutoCaption] = useState(true);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const blobUrlsRef = useRef<string[]>([]);

  const revokeAllBlobs = () => {
    blobUrlsRef.current.forEach((u) => URL.revokeObjectURL(u));
    blobUrlsRef.current = [];
  };

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
    return () => revokeAllBlobs();
  }, []);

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

  const loadGallery = async (lbId: string) => {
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
  };

  useEffect(() => {
    if (selectedLogbookId && token) {
      void loadGallery(selectedLogbookId);
    }
  }, [selectedLogbookId, token]);

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !selectedLogbookId || !file) return;
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('logbook_id', selectedLogbookId);
      if (caption.trim()) fd.append('caption', caption.trim());
      fd.append('auto_caption', autoCaption && !caption.trim() ? 'true' : 'false');
      const uploaded = await mediaApi.upload(fd, token);
      setFile(null);
      setCaption('');
      const isVid = uploaded.type === 'video';
      const gpsMsg = uploaded.gps_latitude !== null && uploaded.gps_longitude !== null
        ? ` Rozpoznána poloha: ${formatCoords(uploaded.gps_latitude, uploaded.gps_longitude, 4)}.`
        : ' (Bez GPS metadat.)';
      const aiMsg = uploaded.ai_captioned ? ' ✨ Njořðr AI vygeneroval popisek.' : '';
      setNotice(`${isVid ? 'Video nahráno' : 'Fotografie nahrána'} a připnuto k záznamu deníku.${gpsMsg}${aiMsg}`);
      await loadGallery(selectedLogbookId);
    } catch (err: any) {
      setError(err?.message || 'Nahrání média selhalo.');
    } finally {
      setUploading(false);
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
              Automatické čtení EXIF/ISO 6709 GPS, času pořízení, náhledů videí a Njořðr AI popisků s připnutím na mapu.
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

        {error && <div role="alert" className="p-3 bg-red-950/70 border border-red-700 rounded-lg text-red-200 text-xs">{error}</div>}
        {notice && <div className="p-3 bg-emerald-950/70 border border-emerald-700 rounded-lg text-emerald-200 text-xs">{notice}</div>}

        {/* Upload form */}
        <form onSubmit={handleUpload} className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-3">
          <div className="flex flex-col md:flex-row items-stretch md:items-end gap-3">
            <div className="flex-1 min-w-0">
              <label className="block text-xs text-slate-400 mb-1">
                JPEG/PNG/WEBP (max 15 MB) · MP4/MOV/WEBM (max 50 MB)
              </label>
              <input
                type="file"
                accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm"
                onChange={(e) => setFile(e.target.files?.[0] || null)}
                className="w-full text-xs text-slate-300 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:bg-slate-700 file:text-slate-100 hover:file:bg-slate-600"
                required
              />
            </div>
            <div className="flex-1 min-w-0">
              <label className="block text-xs text-slate-400 mb-1">Popisek (volitelný)</label>
              <input
                type="text"
                value={caption}
                onChange={(e) => setCaption(e.target.value)}
                placeholder="Např. Západ slunce v zátoce Sivota"
                maxLength={255}
                className="w-full px-3 py-1.5 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100"
              />
            </div>
            <button
              type="submit"
              disabled={uploading || !file || !selectedLogbookId}
              className="px-5 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-700 text-white rounded-lg text-sm font-semibold transition shrink-0"
            >
              {uploading ? 'Nahrávám…' : '+ Nahrát médium'}
            </button>
          </div>
          <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={autoCaption}
              onChange={(e) => setAutoCaption(e.target.checked)}
              className="rounded bg-slate-800 border-slate-600 text-blue-600"
            />
            ✨ Vygenerovat popisek pomocí Njořðr AI (pokud není vyplněn ručně)
          </label>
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
                        <p className="font-mono text-[11px] text-emerald-400">📍 {formatCoords(item.gps_latitude, item.gps_longitude, 4)}</p>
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
