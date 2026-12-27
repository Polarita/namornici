'use client';
import { appPath } from '@/lib/paths';

import { Suspense, useEffect, useState } from 'react';
import Link from 'next/link';
import { syncOfflineEntries, blockedEntryCount } from '@/lib/offline-entries';
import { useSearchParams } from 'next/navigation';
import { authApi, vesselsApi, logbooksApi, entriesApi, exportApi, aiApi, VesselAutomationState } from '@/lib/api';
import { formatCoords } from '@/lib/units';
import Navbar from '@/components/Navbar';

interface Vessel {
  id: string;
  name: string;
  vessel_type?: string;
}

interface Logbook {
  id: string;
  title: string;
  vessel_id: string;
  status: string;
  slug?: string | null;
  visibility?: 'public' | 'unlisted' | 'private' | string;
  voyage_type?: 'sailing' | 'travel' | string;
  is_public?: boolean;
}

interface LogbookEntry {
  id: string;
  timestamp: string;
  latitude: number | null;
  longitude: number | null;
  course: number | null;
  speed: number | null;
  temperature?: number | null;
  engine_hours?: number | null;
  fuel_level?: number | null;
  battery_level?: number | null;
  notes: string | null;
  ai_comment: string | null;
  category: string;
  is_locked: boolean;
}

function LogbookContent() {
  const searchParams = useSearchParams();
  const [vessels, setVessels] = useState<Vessel[]>([]);
  const [logbooks, setLogbooks] = useState<Logbook[]>([]);
  const [entries, setEntries] = useState<LogbookEntry[]>([]);
  
  const [selectedVesselId, setSelectedVesselId] = useState<string>('');
  const [selectedLogbookId, setSelectedLogbookId] = useState<string>('');
  
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [blockedEntries, setBlockedEntries] = useState(0);
  
  // Modals / Quick forms
  const [showVesselForm, setShowVesselForm] = useState(false);
  const [vesselName, setVesselName] = useState('');
  const [vesselType, setVesselType] = useState('Sailing Yacht');
  const [vesselLoading, setVesselLoading] = useState(false);

  const [showLogbookForm, setShowLogbookForm] = useState(false);
  const [logbookTitle, setLogbookTitle] = useState('');
  const [voyageFrom, setVoyageFrom] = useState('');
  const [voyageTo, setVoyageTo] = useState('');
  const [visibility, setVisibility] = useState<'public' | 'unlisted' | 'private'>('public');
  const [voyageType, setVoyageType] = useState<'sailing' | 'travel'>('sailing');
  const [userHandle, setUserHandle] = useState<string | null>(null);
  const [visibilitySaving, setVisibilitySaving] = useState(false);
  const [logbookLoading, setLogbookLoading] = useState(false);
  const [shareModalUrl, setShareModalUrl] = useState<string | null>(null);
  const [copiedToClipboard, setCopiedToClipboard] = useState(false);
  const [automation, setAutomation] = useState<VesselAutomationState | null>(null);
  const [chronicleOpen, setChronicleOpen] = useState(false);
  const [chronicleText, setChronicleText] = useState('');
  const [chronicleLoading, setChronicleLoading] = useState(false);
  const [chronicleStats, setChronicleStats] = useState<Record<string, any> | null>(null);

  const [mounted, setMounted] = useState(false);
  const [token, setToken] = useState<string | null>(null);

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
  }, []);

  useEffect(() => {
    if (searchParams.get('showForm') === 'true') {
      setShowLogbookForm(true);
    }
  }, [searchParams]);

  // 1. Initial Load: Fetch Vessels
  useEffect(() => {
    if (!mounted || !token) {
      if (mounted) setLoading(false);
      return;
    }
    
    async function loadInitialData() {
      try {
        setLoading(true);
        const [vesselsList, me] = await Promise.all([
          vesselsApi.list(token!),
          authApi.getMe(token!).catch(() => null),
        ]);
        if (me?.handle) {
          setUserHandle(String(me.handle).replace(/^@+/, '').trim() || null);
        }
        setVessels(vesselsList);
        
        const savedVesselId = localStorage.getItem('selectedVesselId');
        if (savedVesselId && vesselsList.some((v: Vessel) => v.id === savedVesselId)) {
          setSelectedVesselId(savedVesselId);
        } else if (vesselsList.length > 0) {
          setSelectedVesselId(vesselsList[0].id);
          localStorage.setItem('selectedVesselId', vesselsList[0].id);
        } else {
          setSelectedVesselId('');
        }
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : 'Chyba při načítání plavidel';
        setError(msg);
        setLoading(false);
      }
    }
    
    loadInitialData();
  }, [mounted, token]);

  // 2. Load Logbooks when selected vessel changes (or all logbooks including archived if empty)
  useEffect(() => {
    if (!token) return;

    async function loadLogbooks() {
      try {
        setLoading(true);
        setError('');
        const logbooksList = await logbooksApi.list(token!, selectedVesselId || undefined);
        setLogbooks(logbooksList);

        if (logbooksList.length > 0) {
          // Check localStorage for previously selected logbook
          const savedLogbookId = localStorage.getItem('selectedLogbookId');
          const activeLogbook = logbooksList.find((l: Logbook) => l.id === savedLogbookId) || logbooksList[0];
          setSelectedLogbookId(activeLogbook.id);
          localStorage.setItem('selectedLogbookId', activeLogbook.id);
        } else {
          setSelectedLogbookId('');
          setEntries([]);
          setLoading(false);
        }
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : 'Chyba při načítání deníků';
        setError(msg);
        setLoading(false);
      }
    }

    loadLogbooks();
  }, [token, selectedVesselId]);

  // 3. Load Entries when selected logbook changes
  useEffect(() => {
    if (!token || !selectedLogbookId) {
      setEntries([]);
      return;
    }

    async function loadEntries() {
      try {
        setLoading(true);
        setError('');
        const entriesList = await entriesApi.list(selectedLogbookId, token!);
        setEntries(entriesList);
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : 'Chyba při načítání záznamů';
        setError(msg);
      } finally {
        setLoading(false);
      }
    }

    loadEntries();
  }, [token, selectedLogbookId]);

  useEffect(() => {
    const vId = logbooks.find((l) => l.id === selectedLogbookId)?.vessel_id || selectedVesselId;
    if (!token || !vId) {
      setAutomation(null);
      return;
    }
    aiApi.getAutomation(vId, token)
      .then((res) => setAutomation(res))
      .catch(() => setAutomation(null));
  }, [token, selectedLogbookId, selectedVesselId, logbooks]);

  async function handleToggleAutoLog() {
    if (!token || !automation) return;
    try {
      const updated = await aiApi.updateAutomation(
        automation.vessel_id,
        { auto_log_enabled: !automation.auto_log_enabled },
        token,
      );
      setAutomation(updated);
    } catch (err: any) {
      setError(err?.message || 'Změna automatických zápisů selhala (vyžaduje oprávnění vlastníka).');
    }
  }

  async function handleGenerateChronicle(save = false) {
    if (!token || !selectedLogbookId) return;
    setChronicleLoading(true);
    setChronicleOpen(true);
    try {
      const res = await aiApi.generateChronicle(selectedLogbookId, { save_as_entry: save, language: 'cs' }, token);
      setChronicleText(res.text);
      setChronicleStats(res.stats);
      if (save && res.entry_id) {
        const refreshed = await entriesApi.list(selectedLogbookId, token);
        setEntries(refreshed);
        setChronicleOpen(false);
      }
    } catch (err: any) {
      setError(err?.message || 'Generování večerní kroniky selhalo.');
      setChronicleOpen(false);
    } finally {
      setChronicleLoading(false);
    }
  }

  // 3b. Offline entries synchronizer
  useEffect(() => {
    if (typeof window === 'undefined') return;

    const synchronize = async () => {
      try {
        const sent = await syncOfflineEntries();
        setBlockedEntries(blockedEntryCount());
        if (sent && token && selectedLogbookId) {
          const entriesList = await entriesApi.list(selectedLogbookId, token!);
          setEntries(entriesList);
        }
      } catch {
        // A damaged/unavailable local store must stay intact for recovery.
        console.error('Offline synchronizace není dostupná; fronta zůstala zachována.');
      }
    };

    if (navigator.onLine && token) void synchronize();

    window.addEventListener('online', synchronize);
    return () => window.removeEventListener('online', synchronize);
  }, [token, selectedLogbookId]);

  // Handle vessel creation
  async function handleCreateVessel(e: React.FormEvent) {
    e.preventDefault();
    if (!vesselName.trim() || !token) return;
    
    try {
      setVesselLoading(true);
      setError('');
      const newVessel = await vesselsApi.create({
        name: vesselName,
        vessel_type: vesselType,
      }, token);
      
      setVessels((prev) => [...prev, newVessel]);
      setSelectedVesselId(newVessel.id);
      localStorage.setItem('selectedVesselId', newVessel.id);
      
      setVesselName('');
      setShowVesselForm(false);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Chyba při vytváření plavidla';
      setError(msg);
    } finally {
      setVesselLoading(false);
    }
  }

  // Handle logbook creation
  async function handleCreateLogbook(e: React.FormEvent) {
    e.preventDefault();
    if (!logbookTitle.trim() || !token) return;

    // Determine target vessel id
    let targetVesselId = selectedVesselId;
    if (!targetVesselId && vessels.length > 0) {
      targetVesselId = vessels[0].id;
    }

    try {
      setLogbookLoading(true);
      setError('');
      const newLogbook = await logbooksApi.create({
        vessel_id: targetVesselId || undefined,
        title: logbookTitle,
        voyage_from: voyageFrom || undefined,
        voyage_to: voyageTo || undefined,
        started_at: new Date().toISOString(),
        is_public: visibility === 'public',
        visibility,
        voyage_type: voyageType,
      }, token);

      setLogbooks((prev) => [...prev, newLogbook]);
      setSelectedLogbookId(newLogbook.id);
      localStorage.setItem('selectedLogbookId', newLogbook.id);

      setLogbookTitle('');
      setVoyageFrom('');
      setVoyageTo('');
      setVisibility('public');
      setVoyageType('sailing');
      setShowLogbookForm(false);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Chyba při vytváření deníku';
      setError(msg);
    } finally {
      setLogbookLoading(false);
    }
  }

  // Handle entry delete
  async function handleDeleteEntry(entryId: string) {
    if (!token || !confirm('Opravdu chcete tento záznam smazat?')) return;

    try {
      setError('');
      await entriesApi.delete(entryId, token);
      setEntries((prev) => prev.filter((entry) => entry.id !== entryId));
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Chyba při mazání záznamu';
      setError(msg);
    }
  }

  // Handle logbook delete
  async function handleDeleteLogbook(logbookId: string) {
    if (!token || !logbookId || !confirm('Opravdu chcete tento lodní deník smazat? Všechny jeho záznamy a trasa budou nevratně smazány.')) return;

    try {
      setError('');
      setLoading(true);
      await logbooksApi.delete(logbookId, token);
      
      const updatedLogbooks = logbooks.filter((l) => l.id !== logbookId);
      setLogbooks(updatedLogbooks);
      
      if (updatedLogbooks.length > 0) {
        setSelectedLogbookId(updatedLogbooks[0].id);
        localStorage.setItem('selectedLogbookId', updatedLogbooks[0].id);
      } else {
        setSelectedLogbookId('');
        localStorage.removeItem('selectedLogbookId');
        setEntries([]);
      }
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Chyba při mazání deníku';
      setError(msg);
    } finally {
      setLoading(false);
    }
  }

  // Handle logbook close
  async function handleCloseLogbook() {
    if (!token || !selectedLogbookId || !confirm('Opravdu chcete tento lodní deník uzavřít? Po uzavření již do něj nebude možné přidávat nové záznamy a jeho stav bude uzamčen.')) return;

    try {
      setError('');
      setLoading(true);
      await logbooksApi.close(selectedLogbookId, token);
      
      const logbooksList = await logbooksApi.list(token, selectedVesselId);
      setLogbooks(logbooksList);
      setLoading(false);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Chyba při uzavírání deníku';
      setError(msg);
      setLoading(false);
    }
  }

  const downloadExport = async (format: 'pdf' | 'gpx' | 'csv') => {
    if (!token || !selectedLogbookId) return;
    try {
      setLoading(true);
      setError('');
      const { blob, filename } = await exportApi.download(format, selectedLogbookId, token);
      const blobUrl = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(blobUrl);
    } catch (err: any) {
      setError(err?.message || 'Nepodařilo se exportovat soubor.');
    } finally {
      setLoading(false);
    }
  };

  const handleExportPDF = () => downloadExport('pdf');
  const handleExportGPX = () => downloadExport('gpx');
  const handleExportCSV = () => downloadExport('csv');

  const copyToClipboard = (text: string) => {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).catch(() => fallbackCopyText(text));
    } else {
      fallbackCopyText(text);
    }
  };

  const fallbackCopyText = (text: string) => {
    const textArea = document.createElement('textarea');
    textArea.value = text;
    textArea.style.position = 'fixed';
    textArea.style.left = '-999999px';
    textArea.style.top = '-999999px';
    document.body.appendChild(textArea);
    textArea.focus();
    textArea.select();
    try {
      document.execCommand('copy');
    } catch (err) {
      console.error('Fallback copy failed', err);
    }
    textArea.remove();
  };

  const getPublicShareUrl = (logbookId: string) => {
    if (typeof window === 'undefined') return '';
    const lb = logbooks.find((l) => l.id === logbookId);
    if (userHandle && lb?.slug) {
      return `${window.location.origin}${appPath(`/@${userHandle}/${lb.slug}`)}`;
    }
    return `${window.location.origin}${appPath(`/public/logbook/${logbookId}`)}`;
  };

  const handleUpdateVisibility = async (nextVisibility: 'public' | 'unlisted' | 'private') => {
    if (!token || !selectedLogbookId) return;
    setVisibilitySaving(true);
    setError('');
    try {
      const updated = await logbooksApi.update(
        selectedLogbookId,
        { visibility: nextVisibility },
        token,
      );
      setLogbooks((prev) =>
        prev.map((l) => (l.id === selectedLogbookId ? { ...l, ...updated, visibility: nextVisibility } : l)),
      );
    } catch (err: any) {
      setError(err?.message || 'Změna viditelnosti deníku selhala.');
    } finally {
      setVisibilitySaving(false);
    }
  };

  const handleShareLogbook = () => {
    if (typeof window === 'undefined' || !selectedLogbookId) return;
    const shareUrl = getPublicShareUrl(selectedLogbookId);
    copyToClipboard(shareUrl);
    setShareModalUrl(shareUrl);
    setCopiedToClipboard(true);
  };

  // Hydration state
  if (!mounted) {
    return (
      <div className="min-h-screen bg-slate-900" />
    );
  }

  // Header and layout if not logged in
  if (!token) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-900 text-slate-100">
        <div className="text-center p-6 bg-slate-800 rounded-lg border border-slate-700 max-w-sm">
          <p className="text-lg font-medium mb-4">Pro zobrazení lodního deníku se musíte přihlásit.</p>
          <Link
            href="/login"
            className="inline-block px-6 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg transition"
          >
            Přihlásit se
          </Link>
        </div>
      </div>
    );
  }

  const selectedLogbook = logbooks.find((l) => l.id === selectedLogbookId);

  return (
    <div className="min-h-screen bg-slate-900 text-slate-100 flex flex-col">
      <Navbar />
      {blockedEntries > 0 && (
        <p role="alert" className="bg-amber-950 text-amber-200 px-4 py-3">
          {blockedEntries} zápisů vyžaduje ruční kontrolu po odmítnutí serverem. Data zůstala uložená v tomto prohlížeči; automatické opakování je zastavené.
        </p>
      )}
      {/* Header */}
      <header className="bg-slate-800 border-b border-slate-700 px-6 py-4 flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-4">

          <h1 className="text-xl font-semibold text-slate-100">📖 Lodní deník</h1>
        </div>

        {/* Quick Vessel/Logbook Selection */}
        <div className="flex flex-wrap items-center gap-3">
          {/* Vessel Dropdown */}
          {/* Vessel Selector */}
          <div className="flex min-w-0 max-w-full items-center gap-2 bg-slate-700/50 px-3 py-1.5 rounded-lg border border-slate-600">
            <span className="text-sm text-slate-400">Loď:</span>
            <select
              value={selectedVesselId}
              onChange={(e) => {
                setSelectedVesselId(e.target.value);
                localStorage.setItem('selectedVesselId', e.target.value);
              }}
              className="min-w-0 flex-1 bg-transparent text-sm font-semibold outline-none border-none text-slate-200 cursor-pointer"
            >
              <option value="" className="bg-slate-800 text-slate-100">
                🌐 Všechna plavidla
              </option>
              {vessels.map((v) => (
                <option key={v.id} value={v.id} className="bg-slate-800 text-slate-100">
                  {v.name}
                </option>
              ))}
            </select>
            <button
              onClick={() => setShowVesselForm(true)}
              className="text-xs text-blue-400 hover:text-blue-300 ml-1 font-medium"
              title="Přidat loď"
            >
              + Nová
            </button>
          </div>

          {/* Logbook Dropdown */}
          <div className="flex min-w-0 max-w-full items-center gap-2 bg-slate-700/50 px-3 py-1.5 rounded-lg border border-slate-600">
            <span className="text-sm text-slate-400">Deník:</span>
            {logbooks.length > 0 ? (
              <select
                value={selectedLogbookId}
                onChange={(e) => {
                  setSelectedLogbookId(e.target.value);
                  localStorage.setItem('selectedLogbookId', e.target.value);
                }}
                className="min-w-0 flex-1 bg-transparent text-sm font-semibold outline-none border-none text-slate-200 cursor-pointer"
              >
                {logbooks.map((l) => (
                  <option key={l.id} value={l.id} className="bg-slate-800 text-slate-100">
                    {l.title} ({l.status === 'active' ? 'aktivní' : 'uzavřený'})
                  </option>
                ))}
              </select>
            ) : (
              <span className="text-sm font-semibold text-slate-400">Žádný</span>
            )}
            <button
              onClick={() => setShowLogbookForm(true)}
              className="text-xs text-blue-400 hover:text-blue-300 ml-1 font-medium"
              title="Nový deník"
            >
              + Nový
            </button>
          </div>
        </div>
      </header>

      {/* Main Content Area */}
      <main className="flex-1 p-6 max-w-6xl mx-auto w-full">
        {error && (
          <div className="mb-6 p-4 bg-red-900/40 border border-red-700 rounded-lg text-red-200">
            {error}
          </div>
        )}

        {/* Vessel Form Modal */}
        {showVesselForm && (
          <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4 z-50">
            <form onSubmit={handleCreateVessel} className="bg-slate-800 border border-slate-700 rounded-xl p-6 w-full max-w-md shadow-2xl">
              <h2 className="text-lg font-bold mb-4">🚢 Přidat nové plavidlo</h2>
              <div className="space-y-4 mb-6">
                <div>
                  <label className="block text-sm font-medium text-slate-400 mb-1">Název lodě</label>
                  <input
                    type="text"
                    required
                    value={vesselName}
                    onChange={(e) => setVesselName(e.target.value)}
                    placeholder="Např. Santa Maria"
                    className="w-full px-3 py-2 bg-slate-700 border border-slate-600 rounded-lg text-slate-100 focus:outline-none focus:border-blue-500"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-400 mb-1">Typ plavidla</label>
                  <select
                    value={vesselType}
                    onChange={(e) => setVesselType(e.target.value)}
                    className="w-full px-3 py-2 bg-slate-700 border border-slate-600 rounded-lg text-slate-100 focus:outline-none focus:border-blue-500"
                  >
                    <option value="Sailing Yacht">Plachetnice (Sailing Yacht)</option>
                    <option value="Motor Yacht">Motorová jachta (Motor Yacht)</option>
                    <option value="Catamaran">Katamarán (Catamaran)</option>
                    <option value="Cargo Ship">Nákladní loď (Cargo Ship)</option>
                  </select>
                </div>
              </div>
              <div className="flex justify-end gap-3">
                <button
                  type="button"
                  onClick={() => setShowVesselForm(false)}
                  className="px-4 py-2 bg-slate-700 hover:bg-slate-600 text-slate-300 rounded-lg transition"
                >
                  Zrušit
                </button>
                <button
                  type="submit"
                  disabled={vesselLoading}
                  className="px-4 py-2 bg-blue-600 hover:bg-blue-700 disabled:bg-slate-600 text-white rounded-lg transition"
                >
                  {vesselLoading ? 'Vytvářím...' : 'Vytvořit loď'}
                </button>
              </div>
            </form>
          </div>
        )}

        {/* Logbook Form Modal */}
        {showLogbookForm && (
          <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4 z-50">
            <form onSubmit={handleCreateLogbook} className="bg-slate-800 border border-slate-700 rounded-xl p-6 w-full max-w-md shadow-2xl">
              <h2 className="text-lg font-bold mb-4">📖 Vytvořit nový lodní deník</h2>
              
              {vessels.length === 0 ? (
                <div className="mb-6 p-4 bg-yellow-950/40 border border-yellow-700/60 rounded-lg text-yellow-200 text-sm">
                  <p className="font-medium mb-1">⚠️ Nemáte založené žádné plavidlo</p>
                  <p className="text-xs text-slate-300">Před založením lodního deníku je nutné nejprve vytvořit loď, ke které bude deník patřit.</p>
                  <div className="mt-4 flex justify-end">
                    <button
                      type="button"
                      onClick={() => {
                        setShowLogbookForm(false);
                        setShowVesselForm(true);
                      }}
                      className="px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded text-xs font-semibold transition"
                    >
                      + Vytvořit loď
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  {logbooks.find((l) => l.status === 'active') && (
                    <div className="mb-4 p-3 bg-yellow-950/40 border border-yellow-700/60 rounded-lg text-yellow-200 text-xs leading-relaxed">
                      ⚠️ <strong>Upozornění:</strong> K tomuto plavidlu již máte aktivní deník <strong>&ldquo;{logbooks.find((l) => l.status === 'active')?.title}&rdquo;</strong>. 
                      Pro správnou synchronizaci zápisů z Telegramu doporučujeme nejprve stávající deník uzavřít.
                    </div>
                  )}
                  <div className="space-y-4 mb-6">
                  <div>
                    <label className="block text-sm font-medium text-slate-400 mb-1">Název / Titul deníku</label>
                    <input
                      type="text"
                      required
                      value={logbookTitle}
                      onChange={(e) => setLogbookTitle(e.target.value)}
                      placeholder="Např. Letní plavba 2026"
                      className="w-full px-3 py-2 bg-slate-700 border border-slate-600 rounded-lg text-slate-100 focus:outline-none focus:border-blue-500"
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-sm font-medium text-slate-400 mb-1">Z přístavu</label>
                      <input
                        type="text"
                        value={voyageFrom}
                        onChange={(e) => setVoyageFrom(e.target.value)}
                        placeholder="Např. Split"
                        className="w-full px-3 py-2 bg-slate-700 border border-slate-600 rounded-lg text-slate-100 focus:outline-none focus:border-blue-500"
                      />
                    </div>
                    <div>
                      <label className="block text-sm font-medium text-slate-400 mb-1">Do přístavu</label>
                      <input
                        type="text"
                        value={voyageTo}
                        onChange={(e) => setVoyageTo(e.target.value)}
                        placeholder="Např. Hvar"
                        className="w-full px-3 py-2 bg-slate-700 border border-slate-600 rounded-lg text-slate-100 focus:outline-none focus:border-blue-500"
                      />
                    </div>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-sm font-medium text-slate-400 mb-1">Viditelnost</label>
                      <select
                        value={visibility}
                        onChange={(e) => setVisibility(e.target.value as 'public' | 'unlisted' | 'private')}
                        className="w-full px-3 py-2 bg-slate-700 border border-slate-600 rounded-lg text-slate-100 text-sm focus:outline-none focus:border-blue-500"
                      >
                        <option value="public">🌍 Veřejný</option>
                        <option value="unlisted">🔗 S odkazem</option>
                        <option value="private">🔒 Soukromý</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-sm font-medium text-slate-400 mb-1">Typ cesty</label>
                      <select
                        value={voyageType}
                        onChange={(e) => setVoyageType(e.target.value as 'sailing' | 'travel')}
                        className="w-full px-3 py-2 bg-slate-700 border border-slate-600 rounded-lg text-slate-100 text-sm focus:outline-none focus:border-blue-500"
                      >
                        <option value="sailing">⛵ Plavba</option>
                        <option value="travel">🧭 Cestování</option>
                      </select>
                    </div>
                  </div>
                </div>
                </>
              )}

              <div className="flex justify-end gap-3">
                <button
                  type="button"
                  onClick={() => setShowLogbookForm(false)}
                  className="px-4 py-2 bg-slate-700 hover:bg-slate-600 text-slate-300 rounded-lg transition"
                >
                  Zrušit
                </button>
                <button
                  type="submit"
                  disabled={logbookLoading || vessels.length === 0}
                  className="px-4 py-2 bg-blue-600 hover:bg-blue-700 disabled:bg-slate-600 disabled:text-slate-400 text-white rounded-lg transition"
                >
                  {logbookLoading ? 'Vytvářím...' : 'Vytvořit deník'}
                </button>
              </div>
            </form>
          </div>
        )}

        {/* Dynamic States based on data presence */}
        {vessels.length === 0 ? (
          <div className="text-center py-16 bg-slate-800 rounded-xl border border-slate-700 p-8 max-w-lg mx-auto">
            <span className="text-5xl mb-4 block">🚢</span>
            <h2 className="text-xl font-bold mb-2">Nemáte žádné lodě</h2>
            <p className="text-slate-400 text-sm mb-6">
              Nejprve si vytvořte svou první loď, abyste k ní mohli založit lodní deník.
            </p>
            <button
              onClick={() => setShowVesselForm(true)}
              className="px-6 py-3 bg-blue-600 hover:bg-blue-700 text-white rounded-lg font-medium transition"
            >
              + Vytvořit první loď
            </button>
          </div>
        ) : logbooks.length === 0 ? (
          <div className="text-center py-16 bg-slate-800 rounded-xl border border-slate-700 p-8 max-w-lg mx-auto">
            <span className="text-5xl mb-4 block">📖</span>
            <h2 className="text-xl font-bold mb-2">Nemáte žádné lodní deníky</h2>
            <p className="text-slate-400 text-sm mb-6">
              K této lodi zatím nepatří žádný lodní deník. Založte si jej pro záznam trasy.
            </p>
            <button
              onClick={() => setShowLogbookForm(true)}
              className="px-6 py-3 bg-blue-600 hover:bg-blue-700 text-white rounded-lg font-medium transition"
            >
              + Založit lodní deník
            </button>
          </div>
        ) : !selectedLogbookId ? (
          <div className="text-center py-12">
            <p className="text-slate-400">Vyberte nebo vytvořte lodní deník.</p>
          </div>
        ) : (
          <div className="space-y-6">
            {/* Logbook Dashboard & Quick Action Bar */}
            <div className="bg-slate-800 rounded-xl border border-slate-700 overflow-hidden shadow-lg">
              <div className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div>
                  <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                    <span>📖 {logbooks.find((l) => l.id === selectedLogbookId)?.title}</span>
                    {selectedLogbook?.status === 'active' ? (
                      <span className="px-2 py-0.5 bg-green-500/20 text-green-400 rounded text-xs font-semibold">
                        Aktivní
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 bg-slate-700 text-slate-400 rounded text-xs font-semibold">
                        Uzavřený
                      </span>
                    )}
                    {selectedLogbook && (
                      <select
                        value={selectedLogbook.visibility || (selectedLogbook.is_public === false ? 'private' : 'public')}
                        onChange={(e) => void handleUpdateVisibility(e.target.value as 'public' | 'unlisted' | 'private')}
                        disabled={visibilitySaving}
                        aria-label="Viditelnost deníku"
                        className="px-2 py-0.5 bg-slate-900 border border-slate-600 rounded text-xs font-medium text-slate-200 cursor-pointer disabled:opacity-50"
                      >
                        <option value="public">🌍 Veřejný</option>
                        <option value="unlisted">🔗 S odkazem</option>
                        <option value="private">🔒 Soukromý</option>
                      </select>
                    )}
                    {selectedLogbook?.voyage_type === 'travel' ? (
                      <span className="px-2 py-0.5 bg-orange-950/50 border border-orange-700/40 text-orange-200 rounded text-xs font-medium">
                        🧭 Cestování
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 bg-cyan-950/50 border border-cyan-700/40 text-cyan-200 rounded text-xs font-medium">
                        ⛵ Plavba
                      </span>
                    )}
                  </h2>
                  <p className="text-xs text-slate-400 mt-1">
                    ID: {selectedLogbookId} • Celkem {entries.length} záznamů
                  </p>
                </div>
                <div className="flex gap-2 text-xs md:text-sm">
                  {selectedLogbook?.status === 'active' && (
                    <button
                      onClick={handleCloseLogbook}
                      className="px-4 py-2 bg-yellow-600 hover:bg-yellow-700 text-white rounded-lg font-semibold transition text-sm text-center flex items-center justify-center gap-1.5"
                      title="Uzavřít lodní deník"
                    >
                      <span>🔒 Uzavřít deník</span>
                    </button>
                  )}
                  <button
                    onClick={() => handleDeleteLogbook(selectedLogbookId)}
                    className="px-4 py-2 bg-red-900/40 hover:bg-red-800/60 text-red-200 border border-red-700/50 rounded-lg font-semibold transition text-sm text-center flex items-center justify-center gap-1.5"
                    title="Smazat celý lodní deník"
                  >
                    <span>🗑️ Smazat deník</span>
                  </button>
                  {selectedLogbook?.status === 'active' && (
                    <Link
                      href={`/logbook/new?logbook_id=${selectedLogbookId}&vessel_id=${selectedLogbook?.vessel_id || selectedVesselId}`}
                      className="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg font-semibold transition text-sm text-center flex items-center justify-center gap-1.5"
                    >
                      <span>+ Nový zápis</span>
                    </Link>
                  )}
                </div>
              </div>

              {/* Secondary toolbar for exports and sharing */}
              <div className="bg-slate-800/50 border-t border-slate-700 px-5 py-3 flex flex-wrap items-center gap-2 justify-between">
                <div className="flex flex-wrap gap-2">
                  <button
                    onClick={handleExportPDF}
                    className="px-3 py-1.5 bg-slate-700 hover:bg-slate-600 border border-slate-600 text-slate-200 rounded-lg text-xs font-semibold transition flex items-center gap-1.5"
                    title="Exportovat deník do PDF"
                  >
                    <span>📄 PDF Export</span>
                  </button>
                  <button
                    onClick={handleExportGPX}
                    className="px-3 py-1.5 bg-slate-700 hover:bg-slate-600 border border-slate-600 text-slate-200 rounded-lg text-xs font-semibold transition flex items-center gap-1.5"
                    title="Exportovat trasu jako GPX"
                  >
                    <span>🗺️ GPX Trasa</span>
                  </button>
                  <button
                    onClick={handleExportCSV}
                    className="px-3 py-1.5 bg-slate-700 hover:bg-slate-600 border border-slate-600 text-slate-200 rounded-lg text-xs font-semibold transition flex items-center gap-1.5"
                    title="Exportovat data jako CSV"
                  >
                    <span>📊 CSV Data</span>
                  </button>
                </div>
                
                <div className="flex flex-wrap gap-2 items-center">
                  {automation && (
                    <span className="px-2.5 py-1 bg-slate-900 border border-slate-700 text-slate-300 rounded-lg text-[11px] font-mono">
                      {automation.state === 'UNDERWAY_SAIL' ? '⛵ Plachty' :
                       automation.state === 'UNDERWAY_MOTOR' ? '🚤 Motor' :
                       automation.state === 'ANCHORED' ? '⚓ Kotva' :
                       automation.state === 'MOORED' ? '🏗️ Přístav' : '🧭 Stav: ?'}
                    </span>
                  )}
                  {automation && (
                    <button
                      type="button"
                      onClick={() => void handleToggleAutoLog()}
                      className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition ${
                        automation.auto_log_enabled
                          ? 'bg-indigo-600/20 border-indigo-500/40 text-indigo-300 hover:bg-indigo-600/30'
                          : 'bg-slate-800 border-slate-600 text-slate-400 hover:bg-slate-700'
                      }`}
                    >
                      🤖 Auto-zápisy: {automation.auto_log_enabled ? 'ZAP' : 'VYP'}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleGenerateChronicle(false)}
                    className="px-3 py-1.5 bg-purple-600/20 hover:bg-purple-600/30 border border-purple-500/30 text-purple-300 rounded-lg text-xs font-semibold transition"
                  >
                    🌙 Večerní kronika
                  </button>
                  <Link
                    href="/gallery"
                    className="px-3 py-1.5 bg-slate-700 hover:bg-slate-600 border border-slate-600 text-slate-200 rounded-lg text-xs font-semibold transition"
                  >
                    📸 Fotogalerie
                  </Link>
                  <Link
                    href={`/studio?logbook=${selectedLogbookId}`}
                    className="px-3 py-1.5 bg-cyan-600/20 hover:bg-cyan-600/30 border border-cyan-500/40 text-cyan-300 rounded-lg text-xs font-semibold transition flex items-center gap-1.5"
                    title="Otevřít Njořðr AI Content Studio a generátor MP4 videa"
                  >
                    <span>📣 AI Studio &amp; Video</span>
                  </Link>
                  <button
                    onClick={handleShareLogbook}
                    className="px-3 py-1.5 bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 text-emerald-400 rounded-lg text-xs font-semibold transition flex items-center gap-1.5"
                    title="Kopírovat veřejný odkaz pro sledování plavby"
                  >
                    <span>🔗 Sdílet odkaz plavby</span>
                  </button>
                </div>
              </div>
            </div>

            {/* Entries Display */}
            {loading ? (
              <div className="text-center py-12">
                <div className="animate-pulse space-y-4">
                  <div className="h-24 bg-slate-800 rounded-lg"></div>
                  <div className="h-24 bg-slate-800 rounded-lg"></div>
                  <div className="h-24 bg-slate-800 rounded-lg"></div>
                </div>
                <p className="text-slate-400 mt-4">Načítám záznamy...</p>
              </div>
            ) : entries.length === 0 ? (
              <div className="text-center py-16 bg-slate-800/40 rounded-xl border border-slate-800/80 p-8">
                <span className="text-4xl mb-3 block">📝</span>
                <p className="text-slate-400 text-lg">Žádné záznamy v deníku</p>
                <p className="text-slate-500 text-sm mt-1 mb-6">Zatím nebyly přidány žádné záznamy o plavbě.</p>
                <Link
                  href={`/logbook/new?logbook_id=${selectedLogbookId}&vessel_id=${selectedLogbook?.vessel_id || selectedVesselId}`}
                  className="px-4 py-2 bg-blue-600/20 hover:bg-blue-600/30 text-blue-400 border border-blue-500/30 rounded-lg font-medium transition text-sm"
                >
                  Přidat první záznam
                </Link>
              </div>
            ) : (
              <div className="space-y-4">
                {entries.map((entry) => (
                  <div key={entry.id} className="bg-slate-800 rounded-xl p-5 border border-slate-700 hover:border-slate-600 transition flex flex-col md:flex-row justify-between gap-4">
                    <div className="space-y-3 flex-1">
                      {/* Top metadata */}
                      <div className="flex items-center gap-2 flex-wrap text-xs text-slate-400">
                        <span className="px-2 py-0.5 bg-slate-700 text-slate-300 rounded-md font-medium uppercase tracking-wider">
                          {entry.category}
                        </span>
                        <span>•</span>
                        <span>{new Date(entry.timestamp).toLocaleString('cs-CZ')}</span>
                        {entry.is_locked && (
                          <span className="px-1.5 py-0.5 bg-yellow-950/50 border border-yellow-800/30 text-yellow-400 rounded-md text-[10px] flex items-center gap-1">
                            🔒 Uzamčeno
                          </span>
                        )}
                      </div>

                      {/* Main GPS coordinates & navigation stats */}
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 py-1.5 border-y border-slate-700/50">
                        <div>
                          <p className="text-slate-500 text-[10px] uppercase font-bold tracking-wider">Pozice</p>
                          <p className="text-sm font-semibold text-slate-200 mt-0.5">
                            {entry.latitude !== null && entry.longitude !== null
                              ? formatCoords(entry.latitude, entry.longitude, 4)
                              : 'Nedostupná'}
                          </p>
                        </div>
                        <div>
                          <p className="text-slate-500 text-[10px] uppercase font-bold tracking-wider">Rychlost</p>
                          <p className="text-sm font-semibold text-slate-200 mt-0.5">
                            {entry.speed !== null ? `${entry.speed.toFixed(1)} kn` : '—'}
                          </p>
                        </div>
                        <div>
                          <p className="text-slate-500 text-[10px] uppercase font-bold tracking-wider">Kurs</p>
                          <p className="text-sm font-semibold text-slate-200 mt-0.5">
                            {entry.course !== null ? `${entry.course}°` : '—'}
                          </p>
                        </div>
                        <div>
                          <p className="text-slate-500 text-[10px] uppercase font-bold tracking-wider">ID zápisu</p>
                          <p className="text-xs text-slate-400 font-mono mt-1 select-all" title={entry.id}>
                            {entry.id.substring(0, 8)}...
                          </p>
                        </div>
                      </div>

                      {(entry.temperature !== null && entry.temperature !== undefined ||
                        entry.engine_hours !== null && entry.engine_hours !== undefined ||
                        entry.fuel_level !== null && entry.fuel_level !== undefined ||
                        entry.battery_level !== null && entry.battery_level !== undefined) && (
                        <div className="flex flex-wrap gap-3 text-xs text-slate-300">
                          {entry.temperature !== null && entry.temperature !== undefined && (
                            <span className="px-2 py-0.5 bg-slate-900/60 border border-slate-700 rounded">🌡️ {entry.temperature} °C</span>
                          )}
                          {entry.engine_hours !== null && entry.engine_hours !== undefined && (
                            <span className="px-2 py-0.5 bg-slate-900/60 border border-slate-700 rounded">⚙️ {entry.engine_hours} mth</span>
                          )}
                          {entry.fuel_level !== null && entry.fuel_level !== undefined && (
                            <span className="px-2 py-0.5 bg-slate-900/60 border border-slate-700 rounded">⛽ {entry.fuel_level}%</span>
                          )}
                          {entry.battery_level !== null && entry.battery_level !== undefined && (
                            <span className="px-2 py-0.5 bg-slate-900/60 border border-slate-700 rounded">🔋 {entry.battery_level}</span>
                          )}
                        </div>
                      )}

                      {/* Notes / Narrative */}
                      {entry.notes && (
                        <div>
                          <p className="text-slate-500 text-[10px] uppercase font-bold tracking-wider mb-1">Poznámky</p>
                          <p className="text-slate-300 text-sm whitespace-pre-wrap bg-slate-900/40 p-3 rounded-lg border border-slate-800">
                            {entry.notes}
                          </p>
                        </div>
                      )}

                      {/* AI Comment */}
                      {entry.ai_comment && (
                        <div className="bg-blue-950/20 border border-blue-900/30 p-3 rounded-lg">
                          <p className="text-blue-400 text-xs font-semibold flex items-center gap-1.5">
                            <span>🤖 AI komentář</span>
                          </p>
                          <p className="text-blue-200/90 text-sm mt-1.5 italic whitespace-pre-wrap leading-relaxed">
                            {entry.ai_comment}
                          </p>
                        </div>
                      )}
                    </div>

                    {/* Quick controls on the side */}
                    {!entry.is_locked && (
                      <div className="flex md:flex-col justify-end items-end gap-2 border-t md:border-t-0 md:border-l border-slate-700/50 pt-3 md:pt-0 md:pl-4 min-w-[100px]">
                        <button
                          onClick={() => handleDeleteEntry(entry.id)}
                          className="px-2.5 py-1.5 text-xs text-red-400 hover:text-red-300 hover:bg-red-950/40 border border-red-900/30 rounded-lg transition-all w-full text-center"
                        >
                          Smazat
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </main>

      {/* Share Link Modal */}
      {shareModalUrl && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4 animate-in fade-in duration-200">
          <div className="bg-slate-900 border border-slate-700/80 rounded-2xl max-w-lg w-full p-6 space-y-5 shadow-2xl relative">
            <button
              onClick={() => setShareModalUrl(null)}
              className="absolute top-4 right-4 text-slate-400 hover:text-white text-xl font-bold transition"
            >
              ✕
            </button>

            <div className="flex items-center gap-3">
              <div className="p-3 bg-emerald-500/20 text-emerald-400 rounded-xl border border-emerald-500/30 text-2xl">
                🔗
              </div>
              <div>
                <h3 className="text-lg font-bold text-white flex items-center gap-2">
                  Veřejné sdílení plavby
                  <span className="text-[10px] bg-emerald-950 text-emerald-400 border border-emerald-800 px-2 py-0.5 rounded-full font-mono">Veřejný odkaz</span>
                </h3>
                <p className="text-xs text-slate-400">Odkaz pro veřejné sledování trasy plavby bez přihlášení</p>
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex justify-between items-center">
                <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider">
                  Veřejný odkaz na lodní deník
                </label>
              </div>
              <div className="flex items-center gap-2 bg-slate-950 p-2.5 rounded-xl border border-slate-800">
                <input
                  type="text"
                  readOnly
                  value={shareModalUrl}
                  className="bg-transparent text-sm text-emerald-300 font-mono flex-1 outline-none px-2 select-all"
                  onClick={(e) => (e.target as HTMLInputElement).select()}
                />
                <button
                  onClick={() => {
                    copyToClipboard(shareModalUrl);
                    setCopiedToClipboard(true);
                  }}
                  className="px-3.5 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white rounded-lg text-xs font-semibold transition flex items-center gap-1 shadow shrink-0"
                >
                  {copiedToClipboard ? '✅ Zkopírováno' : '📋 Zkopírovat'}
                </button>
              </div>
            </div>

            <div className="pt-3 flex flex-col sm:flex-row justify-between items-center gap-3 border-t border-slate-800">
              <a
                href={shareModalUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="text-xs text-blue-400 hover:text-blue-300 underline font-medium flex items-center gap-1"
              >
                🚀 Otevřít odkaz v novém okně ↗
              </a>
              <button
                onClick={() => setShareModalUrl(null)}
                className="w-full sm:w-auto px-5 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold rounded-lg transition"
              >
                Zavřít
              </button>
            </div>
          </div>
        </div>
      )}

      {chronicleOpen && (
        <div className="fixed inset-0 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4 z-50">
          <div className="bg-slate-800 border border-slate-700 rounded-xl p-6 w-full max-w-lg shadow-2xl space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-lg font-bold text-slate-100">🌙 Večerní kronika plavby</h3>
              <button onClick={() => setChronicleOpen(false)} className="text-slate-400 hover:text-white text-xl font-bold">&times;</button>
            </div>
            {chronicleLoading ? (
              <p className="text-sm text-slate-400 py-6 text-center">Sestavuji denní shrnutí...</p>
            ) : (
              <>
                {chronicleStats && (
                  <div className="grid grid-cols-3 gap-2 text-center text-xs bg-slate-900/70 rounded-lg p-3 border border-slate-700">
                    <div><div className="text-slate-400">Vzdálenost</div><div className="font-bold text-white">{chronicleStats.distance_nm} NM</div></div>
                    <div><div className="text-slate-400">Prům. / Max</div><div className="font-bold text-white">{chronicleStats.avg_speed_kn} / {chronicleStats.max_speed_kn} kn</div></div>
                    <div><div className="text-slate-400">GPS / Zápisy</div><div className="font-bold text-white">{chronicleStats.gps_points_count} / {chronicleStats.entries_count}</div></div>
                  </div>
                )}
                <p className="text-sm text-slate-200 leading-relaxed whitespace-pre-wrap bg-slate-900/50 border border-slate-700 rounded-lg p-4">
                  {chronicleText}
                </p>
                <div className="flex justify-end gap-2">
                  <button onClick={() => setChronicleOpen(false)} className="px-4 py-2 bg-slate-700 hover:bg-slate-600 text-slate-200 rounded-lg text-sm">Zavřít</button>
                  {selectedLogbook?.status === 'active' && (
                    <button onClick={() => void handleGenerateChronicle(true)} className="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-sm font-semibold">
                      Uložit do deníku
                    </button>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default function LogbookPage() {
  return <Suspense fallback={<p>Načítám deník...</p>}><LogbookContent /></Suspense>;
}
