'use client';

import { Suspense, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import Navbar from '@/components/Navbar';
import {
  authApi,
  logbooksApi,
  SocialDraft,
  studioApi,
  UserProfile,
  vesselsApi,
} from '@/lib/api';
import { appPath } from '@/lib/paths';

interface Vessel {
  id: string;
  name: string;
}

interface Logbook {
  id: string;
  vessel_id: string;
  title: string;
  slug?: string | null;
  status: string;
  visibility?: string;
}

const CHANNEL_META: Record<string, { label: string; icon: string; badgeClass: string }> = {
  facebook: {
    label: 'Facebook',
    icon: '📘',
    badgeClass: 'bg-blue-950/60 border-blue-700/50 text-blue-200',
  },
  instagram: {
    label: 'Instagram',
    icon: '📸',
    badgeClass: 'bg-pink-950/60 border-pink-700/50 text-pink-200',
  },
  article: {
    label: 'Článek / Cestopis',
    icon: '📰',
    badgeClass: 'bg-emerald-950/60 border-emerald-700/50 text-emerald-200',
  },
  youtube: {
    label: 'YouTube popis',
    icon: '🎬',
    badgeClass: 'bg-red-950/60 border-red-700/50 text-red-200',
  },
  video_recap: {
    label: 'Recap Video (MP4)',
    icon: '🎥',
    badgeClass: 'bg-purple-950/60 border-purple-700/50 text-purple-200',
  },
};

function formatHashtags(raw?: string[] | string | null): string {
  if (!raw) return '';
  if (Array.isArray(raw)) return raw.join(' ');
  return String(raw);
}

function StudioContent() {
  const searchParams = useSearchParams();
  const queryLogbookId = searchParams.get('logbook');

  const [mounted, setMounted] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [me, setMe] = useState<UserProfile | null>(null);

  const [vessels, setVessels] = useState<Vessel[]>([]);
  const [logbooks, setLogbooks] = useState<Logbook[]>([]);
  const [selectedVesselId, setSelectedVesselId] = useState('');
  const [selectedLogbookId, setSelectedLogbookId] = useState('');

  const [drafts, setDrafts] = useState<SocialDraft[]>([]);
  const [loadingInit, setLoadingInit] = useState(true);
  const [loadingDrafts, setLoadingDrafts] = useState(false);
  const [generatingChannel, setGeneratingChannel] = useState<string | null>(null);
  const [renderingVideo, setRenderingVideo] = useState(false);
  const [videoAspect, setVideoAspect] = useState<'16:9' | '9:16'>('16:9');
  const [slideDuration, setSlideDuration] = useState<number>(3.0);

  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [copiedPublicUrl, setCopiedPublicUrl] = useState(false);
  const [publishingId, setPublishingId] = useState<string | null>(null);

  // Inline editing state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editBody, setEditBody] = useState('');
  const [editHashtags, setEditHashtags] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);

  // Authenticated blob URLs for rendered MP4 videos
  const [videoBlobUrls, setVideoBlobUrls] = useState<Record<string, string>>({});
  const [videoLoadingIds, setVideoLoadingIds] = useState<Record<string, boolean>>({});
  const [videoErrors, setVideoErrors] = useState<Record<string, string>>({});
  const blobUrlsRef = useRef<Record<string, string>>({});

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
  }, []);

  useEffect(() => {
    return () => {
      Object.values(blobUrlsRef.current).forEach((u) => URL.revokeObjectURL(u));
      blobUrlsRef.current = {};
    };
  }, []);

  // Load user, vessels, and all logbooks
  useEffect(() => {
    if (!mounted || !token) {
      if (mounted) setLoadingInit(false);
      return;
    }

    let cancelled = false;
    setLoadingInit(true);
    Promise.all([
      authApi.getMe(token).catch(() => null),
      vesselsApi.list(token),
      logbooksApi.list(token),
    ])
      .then(([profile, vList, lbList]) => {
        if (cancelled) return;
        setMe(profile);
        const typedVessels = (vList || []) as Vessel[];
        const typedLogbooks = (lbList || []) as Logbook[];
        setVessels(typedVessels);
        setLogbooks(typedLogbooks);

        let initialLb: Logbook | undefined;
        if (queryLogbookId) {
          initialLb = typedLogbooks.find((l) => l.id === queryLogbookId);
        }
        if (!initialLb) {
          const savedLbId = localStorage.getItem('selectedLogbookId');
          initialLb = typedLogbooks.find((l) => l.id === savedLbId) || typedLogbooks[0];
        }

        if (initialLb) {
          setSelectedLogbookId(initialLb.id);
          setSelectedVesselId(initialLb.vessel_id || '');
        } else if (typedVessels.length > 0) {
          setSelectedVesselId(typedVessels[0].id);
        }
      })
      .catch((err: any) => {
        if (!cancelled) setError(err?.message || 'Nepodařilo se načíst data pro AI Studio.');
      })
      .finally(() => {
        if (!cancelled) setLoadingInit(false);
      });

    return () => {
      cancelled = true;
    };
  }, [mounted, token, queryLogbookId]);

  const filteredLogbooks = selectedVesselId
    ? logbooks.filter((l) => l.vessel_id === selectedVesselId)
    : logbooks;

  const selectedLogbook = logbooks.find((l) => l.id === selectedLogbookId) || null;
  const cleanHandle = me?.handle ? String(me.handle).replace(/^@+/, '').trim() : '';
  const publicVoyagePath =
    cleanHandle && selectedLogbook?.slug
      ? `/@${cleanHandle}/${selectedLogbook.slug}`
      : selectedLogbook
        ? `/public/logbook/${selectedLogbook.id}`
        : null;
  const publicVoyageUrl =
    typeof window !== 'undefined' && publicVoyagePath
      ? `${window.location.origin}${appPath(publicVoyagePath)}`
      : publicVoyagePath
        ? `https://denik.namornici.online${publicVoyagePath}`
        : '';

  // Load drafts when selectedLogbookId changes
  useEffect(() => {
    if (!token || !selectedLogbookId) {
      setDrafts([]);
      return;
    }

    let cancelled = false;
    setLoadingDrafts(true);
    setError(null);
    studioApi
      .listDrafts(selectedLogbookId, token)
      .then((list) => {
        if (!cancelled) setDrafts(Array.isArray(list) ? list : []);
      })
      .catch((err: any) => {
        if (!cancelled) setError(err?.message || 'Nepodařilo se načíst koncepty.');
      })
      .finally(() => {
        if (!cancelled) setLoadingDrafts(false);
      });

    return () => {
      cancelled = true;
    };
  }, [token, selectedLogbookId]);

  // Automatically fetch blob preview for video_recap drafts
  useEffect(() => {
    if (!token) return;
    drafts.forEach((draft) => {
      if (draft.channel !== 'video_recap') return;
      if (blobUrlsRef.current[draft.id] || videoLoadingIds[draft.id] || videoErrors[draft.id]) return;

      setVideoLoadingIds((prev) => ({ ...prev, [draft.id]: true }));
      studioApi
        .fetchVideoBlobUrl(draft.id, token)
        .then((blobUrl) => {
          blobUrlsRef.current[draft.id] = blobUrl;
          setVideoBlobUrls((prev) => ({ ...prev, [draft.id]: blobUrl }));
        })
        .catch((err: any) => {
          setVideoErrors((prev) => ({
            ...prev,
            [draft.id]: err?.message || 'Nepodařilo se načíst video.',
          }));
        })
        .finally(() => {
          setVideoLoadingIds((prev) => ({ ...prev, [draft.id]: false }));
        });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drafts, token]);

  const showToast = (msg: string) => {
    setStatusMsg(msg);
    setTimeout(() => setStatusMsg(null), 4000);
  };

  const handleGenerate = async (channel: 'facebook' | 'instagram' | 'article' | 'youtube') => {
    if (!token || !selectedLogbookId) return;
    setGeneratingChannel(channel);
    setError(null);
    try {
      const created = await studioApi.generate(
        selectedLogbookId,
        { channel, language: 'cs' },
        token,
      );
      setDrafts((prev) => [created, ...prev]);
      showToast(`✅ Koncept pro ${CHANNEL_META[channel]?.label || channel} byl vygenerován.`);
    } catch (err: any) {
      setError(err?.message || 'Generování obsahu selhalo.');
    } finally {
      setGeneratingChannel(null);
    }
  };

  const handleRenderVideo = async () => {
    if (!token || !selectedLogbookId) return;
    setRenderingVideo(true);
    setError(null);
    try {
      const created = await studioApi.renderVideo(
        selectedLogbookId,
        { aspect: videoAspect, slide_duration_s: slideDuration },
        token,
      );
      setDrafts((prev) => [created, ...prev]);
      showToast(`🎥 MP4 recap video (${videoAspect}) bylo vygenerováno.`);
    } catch (err: any) {
      setError(err?.message || 'Generování MP4 videa selhalo.');
    } finally {
      setRenderingVideo(false);
    }
  };

  const startEdit = (draft: SocialDraft) => {
    setEditingId(draft.id);
    setEditTitle(draft.title || '');
    setEditBody(draft.body || '');
    setEditHashtags(formatHashtags(draft.hashtags));
  };

  const cancelEdit = () => {
    setEditingId(null);
    setEditTitle('');
    setEditBody('');
    setEditHashtags('');
  };

  const handleSaveEdit = async (draftId: string) => {
    if (!token) return;
    setSavingEdit(true);
    setError(null);
    try {
      const updated = await studioApi.updateDraft(
        draftId,
        {
          title: editTitle,
          body: editBody,
          hashtags: editHashtags
            .split(/[\s,]+/)
            .map((t) => t.trim())
            .filter(Boolean),
        },
        token,
      );
      setDrafts((prev) => prev.map((d) => (d.id === draftId ? updated : d)));
      cancelEdit();
      showToast('✅ Koncept byl uložen.');
    } catch (err: any) {
      setError(err?.message || 'Uložení změn selhalo.');
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDelete = async (draftId: string) => {
    if (!token || !confirm('Opravdu chcete tento koncept smazat?')) return;
    setError(null);
    try {
      await studioApi.deleteDraft(draftId, token);
      if (blobUrlsRef.current[draftId]) {
        URL.revokeObjectURL(blobUrlsRef.current[draftId]);
        delete blobUrlsRef.current[draftId];
        setVideoBlobUrls((prev) => {
          const next = { ...prev };
          delete next[draftId];
          return next;
        });
      }
      setDrafts((prev) => prev.filter((d) => d.id !== draftId));
      showToast('🗑️ Koncept byl smazán.');
    } catch (err: any) {
      setError(err?.message || 'Smazání konceptu selhalo.');
    }
  };

  const handlePublishWebhook = async (draftId: string) => {
    if (!token) return;
    setPublishingId(draftId);
    setError(null);
    try {
      const updated = await studioApi.publishWebhook(draftId, token);
      setDrafts((prev) => prev.map((d) => (d.id === draftId ? updated : d)));
      showToast('⚡ Odesláno na Webhook.');
    } catch (err: any) {
      setError(err?.message || 'Odeslání na Webhook selhalo. Zkontrolujte URL v Nastavení.');
    } finally {
      setPublishingId(null);
    }
  };

  const copyDraftText = (draft: SocialDraft) => {
    const parts = [
      draft.title?.trim() || '',
      draft.body?.trim() || '',
      formatHashtags(draft.hashtags).trim(),
    ].filter(Boolean);
    const fullText = parts.join('\n\n');
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(fullText).catch(() => {});
    }
    setCopiedId(draft.id);
    setTimeout(() => setCopiedId(null), 2500);
  };

  const handleDownloadVideo = (draft: SocialDraft) => {
    const url = videoBlobUrls[draft.id];
    if (!url) return;
    const a = document.createElement('a');
    a.href = url;
    const safeSlug = (selectedLogbook?.slug || draft.id.slice(0, 8)).replace(/[^a-zA-Z0-9_-]/g, '_');
    const aspectTag = (draft.video_aspect || 'recap').replace(':', 'x');
    a.download = `logbook_${safeSlug}_${aspectTag}.mp4`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  if (!mounted) {
    return <div className="min-h-screen bg-slate-950" />;
  }

  if (!token) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
        <Navbar />
        <main className="flex-1 flex flex-col items-center justify-center p-6 gap-4 text-center">
          <p className="text-slate-300">Pro použití Njořðr AI Studia se musíte přihlásit.</p>
          <Link
            href="/login"
            className="px-5 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-sm font-semibold transition"
          >
            Přihlásit se
          </Link>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      <Navbar />

      <main className="flex-1 max-w-6xl w-full mx-auto px-4 sm:px-6 py-6 space-y-6">
        {/* Header */}
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-slate-800 pb-4">
          <div>
            <h1 className="text-2xl font-bold text-white flex items-center gap-2">
              <span>📣</span>
              <span>Njořðr AI Content Studio</span>
            </h1>
            <p className="text-xs sm:text-sm text-slate-400 mt-1">
              Generujte příspěvky na sociální sítě, cestopisy i automatická MP4 recap videa z vašich plaveb.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-2 bg-slate-900 border border-slate-700 rounded-lg px-3 py-1.5">
              <span className="text-xs text-slate-400">Loď:</span>
              <select
                value={selectedVesselId}
                onChange={(e) => {
                  const nextV = e.target.value;
                  setSelectedVesselId(nextV);
                  const nextLb = nextV
                    ? logbooks.find((l) => l.vessel_id === nextV)
                    : logbooks[0];
                  setSelectedLogbookId(nextLb?.id || '');
                }}
                className="bg-transparent text-xs font-semibold text-slate-100 outline-none cursor-pointer"
              >
                <option value="" className="bg-slate-900">Všechny lodě</option>
                {vessels.map((v) => (
                  <option key={v.id} value={v.id} className="bg-slate-900">
                    {v.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-2 bg-slate-900 border border-slate-700 rounded-lg px-3 py-1.5">
              <span className="text-xs text-slate-400">Deník:</span>
              <select
                value={selectedLogbookId}
                onChange={(e) => {
                  setSelectedLogbookId(e.target.value);
                  localStorage.setItem('selectedLogbookId', e.target.value);
                }}
                className="bg-transparent text-xs font-semibold text-slate-100 outline-none cursor-pointer max-w-[240px]"
              >
                {filteredLogbooks.length === 0 ? (
                  <option value="" className="bg-slate-900">Žádný deník</option>
                ) : (
                  filteredLogbooks.map((lb) => (
                    <option key={lb.id} value={lb.id} className="bg-slate-900">
                      {lb.title}
                    </option>
                  ))
                )}
              </select>
            </div>
          </div>
        </div>

        {error && (
          <div role="alert" className="p-3.5 bg-red-950/60 border border-red-800 rounded-xl text-red-200 text-sm">
            {error}
          </div>
        )}

        {statusMsg && (
          <div className="p-3.5 bg-emerald-950/60 border border-emerald-800 rounded-xl text-emerald-200 text-sm">
            {statusMsg}
          </div>
        )}

        {loadingInit ? (
          <div className="py-12 text-center text-slate-400 text-sm">Načítám lodní deníky…</div>
        ) : !selectedLogbook ? (
          <div className="rounded-2xl bg-slate-900 border border-slate-800 p-10 text-center space-y-3">
            <div className="text-4xl">📖</div>
            <p className="text-slate-300 font-medium">Vyberte nebo založte lodní deník pro tvorbu obsahu.</p>
            <Link
              href="/logbook"
              className="inline-block px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-sm font-semibold transition"
            >
              Přejít do Deníků
            </Link>
          </div>
        ) : (
          <>
            {/* Public URL Banner */}
            <section className="rounded-xl bg-slate-900 border border-slate-800 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-0.5 min-w-0">
                <div className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                  Veřejná adresa cesty
                </div>
                <div className="text-xs sm:text-sm font-mono text-cyan-300 truncate">
                  {publicVoyageUrl}
                </div>
                {(!cleanHandle || !selectedLogbook.slug) && (
                  <p className="text-[11px] text-amber-300">
                    Pro hezkou adresu <code className="font-mono text-amber-200">/@handle/slug</code> si nastavte @handle v{' '}
                    <Link href="/settings" className="underline hover:text-amber-200">
                      Nastavení
                    </Link>
                    .
                  </p>
                )}
              </div>
              {publicVoyagePath && (
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => {
                      if (navigator.clipboard && window.isSecureContext) {
                        navigator.clipboard.writeText(publicVoyageUrl).catch(() => {});
                      }
                      setCopiedPublicUrl(true);
                      setTimeout(() => setCopiedPublicUrl(false), 2500);
                    }}
                    className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 border border-slate-700 rounded-lg text-xs font-medium text-slate-200 transition"
                  >
                    {copiedPublicUrl ? '✅ Zkopírováno' : '📋 Kopírovat'}
                  </button>
                  <Link
                    href={publicVoyagePath}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="px-3 py-1.5 bg-cyan-600/20 hover:bg-cyan-600/30 border border-cyan-500/40 rounded-lg text-xs font-semibold text-cyan-200 transition"
                  >
                    Otevřít ↗
                  </Link>
                </div>
              )}
            </section>

            {/* 4 AI Content Generation Action Buttons */}
            <section className="space-y-3">
              <h2 className="text-sm font-semibold text-slate-200">✨ Vygenerovat nový text pomocí Njořðr AI</h2>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                <button
                  type="button"
                  disabled={generatingChannel !== null}
                  onClick={() => void handleGenerate('facebook')}
                  className="rounded-xl p-4 bg-blue-950/50 hover:bg-blue-900/60 disabled:opacity-50 border border-blue-700/50 text-left transition space-y-1 shadow"
                >
                  <div className="text-xl">📘</div>
                  <div className="text-sm font-bold text-blue-100">
                    {generatingChannel === 'facebook' ? 'Generuji…' : 'Facebook příspěvek'}
                  </div>
                  <div className="text-[11px] text-blue-300/80">Poutavý příběh s odkazem na mapu</div>
                </button>

                <button
                  type="button"
                  disabled={generatingChannel !== null}
                  onClick={() => void handleGenerate('instagram')}
                  className="rounded-xl p-4 bg-pink-950/50 hover:bg-pink-900/60 disabled:opacity-50 border border-pink-700/50 text-left transition space-y-1 shadow"
                >
                  <div className="text-xl">📸</div>
                  <div className="text-sm font-bold text-pink-100">
                    {generatingChannel === 'instagram' ? 'Generuji…' : 'Instagram popisek'}
                  </div>
                  <div className="text-[11px] text-pink-300/80">Krátký text + hashtagy</div>
                </button>

                <button
                  type="button"
                  disabled={generatingChannel !== null}
                  onClick={() => void handleGenerate('article')}
                  className="rounded-xl p-4 bg-emerald-950/50 hover:bg-emerald-900/60 disabled:opacity-50 border border-emerald-700/50 text-left transition space-y-1 shadow"
                >
                  <div className="text-xl">📰</div>
                  <div className="text-sm font-bold text-emerald-100">
                    {generatingChannel === 'article' ? 'Generuji…' : 'Článek / Cestopis'}
                  </div>
                  <div className="text-[11px] text-emerald-300/80">Delší reportáž na blog / web</div>
                </button>

                <button
                  type="button"
                  disabled={generatingChannel !== null}
                  onClick={() => void handleGenerate('youtube')}
                  className="rounded-xl p-4 bg-red-950/50 hover:bg-red-900/60 disabled:opacity-50 border border-red-700/50 text-left transition space-y-1 shadow"
                >
                  <div className="text-xl">🎬</div>
                  <div className="text-sm font-bold text-red-100">
                    {generatingChannel === 'youtube' ? 'Generuji…' : 'YouTube popis & kapitoly'}
                  </div>
                  <div className="text-[11px] text-red-300/80">Titulek, časové značky a SEO</div>
                </button>
              </div>
            </section>

            {/* Automatic MP4 Recap Video Panel */}
            <section className="rounded-2xl bg-gradient-to-br from-purple-950/40 via-slate-900 to-slate-900 border border-purple-700/40 p-5 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <h2 className="text-base font-bold text-purple-100 flex items-center gap-2">
                    <span>🎥</span>
                    <span>Automatické Recap Video (MP4)</span>
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Sestříhá fotografie, klíčové statistiky a popisky plavby do hotového MP4 videa přes ffmpeg.
                  </p>
                </div>
                <div className="flex items-center gap-2 bg-slate-950/70 border border-slate-700 rounded-lg p-1 self-start sm:self-auto">
                  <button
                    type="button"
                    onClick={() => setVideoAspect('16:9')}
                    className={`px-3 py-1.5 rounded-md text-xs font-semibold transition ${
                      videoAspect === '16:9'
                        ? 'bg-purple-600 text-white'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    16:9 YouTube
                  </button>
                  <button
                    type="button"
                    onClick={() => setVideoAspect('9:16')}
                    className={`px-3 py-1.5 rounded-md text-xs font-semibold transition ${
                      videoAspect === '9:16'
                        ? 'bg-purple-600 text-white'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    9:16 Reels / Shorts
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <label className="flex items-center gap-2 text-xs text-slate-300">
                  <span>Délka snímku:</span>
                  <select
                    value={slideDuration}
                    onChange={(e) => setSlideDuration(Number(e.target.value))}
                    className="px-2.5 py-1.5 bg-slate-800 border border-slate-700 rounded-lg text-xs text-slate-100"
                  >
                    <option value={2.0}>2 s</option>
                    <option value={3.0}>3 s</option>
                    <option value={4.0}>4 s</option>
                    <option value={5.0}>5 s</option>
                  </select>
                </label>

                <button
                  type="button"
                  disabled={renderingVideo}
                  onClick={() => void handleRenderVideo()}
                  className="px-5 py-2.5 rounded-xl bg-purple-600 hover:bg-purple-500 disabled:opacity-50 text-white text-sm font-semibold transition shadow-lg shadow-purple-500/20"
                >
                  {renderingVideo ? '⏳ Renderuji MP4 video…' : '✨ Vygenerovat MP4 video z plavby'}
                </button>
              </div>
            </section>

            {/* Saved Drafts List */}
            <section className="space-y-4">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-base font-bold text-white">Uložené koncepty &amp; videa</h2>
                <span className="text-xs font-mono text-slate-400">{drafts.length} položek</span>
              </div>

              {loadingDrafts ? (
                <div className="py-10 text-center text-slate-400 text-sm">Načítám koncepty…</div>
              ) : drafts.length === 0 ? (
                <div className="rounded-xl bg-slate-900/50 border border-slate-800 p-10 text-center text-sm text-slate-400">
                  Zatím nemáte žádné koncepty pro tento deník. Klikněte výše na některý z kanálů nebo vygenerujte MP4 video.
                </div>
              ) : (
                <div className="space-y-4">
                  {drafts.map((draft) => {
                    const meta = CHANNEL_META[draft.channel] || {
                      label: draft.channel,
                      icon: '📝',
                      badgeClass: 'bg-slate-800 border-slate-700 text-slate-200',
                    };
                    const isEditing = editingId === draft.id;
                    const isVideo = draft.channel === 'video_recap';
                    const blobUrl = videoBlobUrls[draft.id];
                    const videoLoading = Boolean(videoLoadingIds[draft.id]);
                    const videoErr = videoErrors[draft.id];
                    const fbShareHref = `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(publicVoyageUrl)}`;

                    return (
                      <article
                        key={draft.id}
                        className="rounded-2xl bg-slate-900 border border-slate-800 p-5 space-y-4 shadow"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border ${meta.badgeClass}`}
                            >
                              {meta.icon} {meta.label}
                            </span>
                            {draft.video_aspect && (
                              <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-[11px] font-mono text-purple-200">
                                {draft.video_aspect}
                              </span>
                            )}
                            {draft.status && (
                              <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-[11px] text-slate-300">
                                {draft.status}
                              </span>
                            )}
                            {draft.ai_powered && (
                              <span className="text-[11px] text-cyan-300">✨ AI</span>
                            )}
                          </div>
                          {draft.created_at && (
                            <span className="text-[11px] text-slate-500">
                              {new Date(draft.created_at).toLocaleString('cs-CZ')}
                            </span>
                          )}
                        </div>

                        {isVideo && (
                          <div className="rounded-xl overflow-hidden bg-black border border-slate-800">
                            {videoLoading ? (
                              <div className="py-12 text-center text-xs text-slate-400">
                                Načítám MP4 video…
                              </div>
                            ) : videoErr ? (
                              <div className="py-8 px-4 text-center text-xs text-red-300">
                                {videoErr}
                              </div>
                            ) : blobUrl ? (
                              <video
                                src={blobUrl}
                                controls
                                playsInline
                                className="w-full max-h-[480px] mx-auto bg-black"
                              />
                            ) : (
                              <div className="py-10 text-center text-xs text-slate-400">
                                Připravuji přehrávač…
                              </div>
                            )}
                          </div>
                        )}

                        {isEditing ? (
                          <div className="space-y-3">
                            <div>
                              <label className="block text-xs text-slate-400 mb-1">Titulek</label>
                              <input
                                type="text"
                                value={editTitle}
                                onChange={(e) => setEditTitle(e.target.value)}
                                className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                              />
                            </div>
                            <div>
                              <label className="block text-xs text-slate-400 mb-1">Text</label>
                              <textarea
                                rows={7}
                                value={editBody}
                                onChange={(e) => setEditBody(e.target.value)}
                                className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                              />
                            </div>
                            <div>
                              <label className="block text-xs text-slate-400 mb-1">Hashtagy</label>
                              <input
                                type="text"
                                value={editHashtags}
                                onChange={(e) => setEditHashtags(e.target.value)}
                                placeholder="#jachting #plavba #namornici"
                                className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-xs text-cyan-300 font-mono focus:outline-none focus:ring-2 focus:ring-blue-500"
                              />
                            </div>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                disabled={savingEdit}
                                onClick={() => void handleSaveEdit(draft.id)}
                                className="px-4 py-1.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white rounded-lg text-xs font-semibold transition"
                              >
                                {savingEdit ? 'Ukládám…' : '💾 Uložit změny'}
                              </button>
                              <button
                                type="button"
                                onClick={cancelEdit}
                                className="px-4 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-xs font-medium transition"
                              >
                                Zrušit
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div className="space-y-2">
                            {draft.title && (
                              <h3 className="text-base font-bold text-white">{draft.title}</h3>
                            )}
                            {draft.body && (
                              <p className="text-sm text-slate-200 leading-relaxed whitespace-pre-wrap bg-slate-950/60 border border-slate-800 rounded-xl p-4">
                                {draft.body}
                              </p>
                            )}
                            {formatHashtags(draft.hashtags) && (
                              <p className="text-xs font-mono text-cyan-300">
                                {formatHashtags(draft.hashtags)}
                              </p>
                            )}
                          </div>
                        )}

                        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-800">
                          {!isEditing && (
                            <button
                              type="button"
                              onClick={() => startEdit(draft)}
                              className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 border border-slate-700 rounded-lg text-xs font-medium text-slate-200 transition"
                            >
                              ✏️ Upravit
                            </button>
                          )}

                          <button
                            type="button"
                            onClick={() => copyDraftText(draft)}
                            className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 border border-slate-700 rounded-lg text-xs font-medium text-slate-200 transition"
                          >
                            {copiedId === draft.id ? '✅ Zkopírováno' : '📋 Kopírovat text'}
                          </button>

                          <a
                            href={fbShareHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={() => copyDraftText(draft)}
                            className="px-3 py-1.5 bg-blue-600/20 hover:bg-blue-600/35 border border-blue-500/40 rounded-lg text-xs font-semibold text-blue-200 transition"
                          >
                            📘 Sdílet na Facebook
                          </a>

                          <button
                            type="button"
                            disabled={publishingId === draft.id}
                            onClick={() => void handlePublishWebhook(draft.id)}
                            className="px-3 py-1.5 bg-amber-600/20 hover:bg-amber-600/35 disabled:opacity-50 border border-amber-500/40 rounded-lg text-xs font-semibold text-amber-200 transition"
                          >
                            {publishingId === draft.id ? 'Odesílám…' : '⚡ Odeslat na Webhook'}
                          </button>

                          {isVideo && blobUrl && (
                            <button
                              type="button"
                              onClick={() => handleDownloadVideo(draft)}
                              className="px-3 py-1.5 bg-purple-600/25 hover:bg-purple-600/40 border border-purple-500/40 rounded-lg text-xs font-semibold text-purple-100 transition"
                            >
                              ⬇ Stáhnout MP4
                            </button>
                          )}

                          <button
                            type="button"
                            onClick={() => void handleDelete(draft.id)}
                            className="ml-auto px-3 py-1.5 bg-red-950/50 hover:bg-red-900/70 border border-red-800/50 rounded-lg text-xs font-medium text-red-200 transition"
                          >
                            🗑️ Smazat
                          </button>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}

export default function StudioPage() {
  return (
    <Suspense fallback={<div className="min-h-screen bg-slate-950 text-slate-300 p-8 text-sm">Načítám AI Studio…</div>}>
      <StudioContent />
    </Suspense>
  );
}
