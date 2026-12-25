'use client';

import React, { useState, useEffect } from 'react';
import { documentsApi } from '@/lib/api';

interface DocumentItem {
  id: string;
  logbook_id?: string;
  vessel_id?: string;
  doc_type: string;
  title: string;
  file_path?: string;
  url?: string;
  file_size?: number;
  file_type?: string;
  ai_status: string;
  ai_summary?: string;
  created_at?: string;
}

interface Props {
  logbookId?: string;
  vesselId?: string;
  token?: string;
  onDataUpdated?: () => void;
}

export default function VoyageDocumentSection({ logbookId, vesselId, token, onDataUpdated }: Props) {
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [urlInput, setUrlInput] = useState('');
  const [showAddUrl, setShowAddUrl] = useState(false);

  const fetchDocs = async () => {
    const activeToken = token || (typeof window !== 'undefined' ? localStorage.getItem('token') || '' : '');
    if (!activeToken) return;
    try {
      setLoading(true);
      const targetId = logbookId || vesselId || 'all';
      const list = await documentsApi.listDocuments(targetId, activeToken);
      setDocuments(list);
    } catch (err: any) {
      setError(err?.message || 'Nepodařilo se načíst dokumenty k plavbě.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchDocs();
  }, [logbookId, vesselId, token]);

  const handleFolderOrFilesUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!e.target.files || e.target.files.length === 0) return;
    const fileList = Array.from(e.target.files);
    const activeToken = token || localStorage.getItem('token') || '';
    const failed: string[] = [];

    try {
      setUploading(true);
      setError(null);
      setNotice(null);
      let uploadedCount = 0;
      for (const file of fileList) {
        if (file.name.startsWith('.') || file.name.toLowerCase() === 'thumbs.db' || file.name.toLowerCase() === 'desktop.ini') {
          continue;
        }
        try {
          const formData = new FormData();
          formData.append('file', file);
          if (logbookId) formData.append('logbook_id', logbookId);
          if (vesselId) formData.append('vessel_id', vesselId);
          await documentsApi.uploadFile(formData, activeToken);
          uploadedCount += 1;
        } catch (singleErr: any) {
          failed.push(`${file.name}: ${singleErr?.message || 'chyba uploadu'}`);
        }
      }
      if (failed.length > 0) {
        setError(`Nepodařilo se nahrát (${failed.length}): ${failed.join('; ')}`);
      } else if (uploadedCount > 0) {
        setNotice(`Nahráno souborů: ${uploadedCount}.`);
      }
      await fetchDocs();
      if (onDataUpdated) onDataUpdated();
    } catch (err: any) {
      setError(`Chyba při nahrávání: ${err?.message || err}`);
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleAddUrl = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!urlInput.trim()) return;
    const activeToken = token || localStorage.getItem('token') || '';

    try {
      setUploading(true);
      setError(null);
      setNotice(null);
      await documentsApi.addUrl({
        logbook_id: logbookId,
        vessel_id: vesselId,
        url: urlInput.trim(),
      }, activeToken);
      setUrlInput('');
      setShowAddUrl(false);
      setNotice('Odkaz byl uložen jako záložka podkladů.');
      await fetchDocs();
      if (onDataUpdated) onDataUpdated();
    } catch (err: any) {
      setError(`Chyba při přidávání odkazu: ${err?.message || err}`);
    } finally {
      setUploading(false);
    }
  };

  const handleAnalyzeDoc = async (docId: string) => {
    const activeToken = token || localStorage.getItem('token') || '';
    try {
      setLoading(true);
      setError(null);
      setNotice(null);
      const res: any = await documentsApi.analyzeDoc(docId, activeToken);
      if (res?.status === 'disabled') {
        setNotice('AI analýza je v aktuální konfiguraci serveru vypnutá (AI_ENABLED=false).');
      } else if (res?.status === 'error') {
        setError(res?.message || 'AI analýza skončila chybou.');
      } else {
        setNotice('AI analýza dokumentu byla dokončena.');
      }
      await fetchDocs();
      if (onDataUpdated) onDataUpdated();
    } catch (err: any) {
      setError(`Chyba při AI analýze: ${err?.message || err}`);
    } finally {
      setLoading(false);
    }
  };

  const handleDeleteDoc = async (docId: string) => {
    const activeToken = token || localStorage.getItem('token') || '';
    if (!confirm('Opravdu smazat tento podklad k plavbě?')) return;
    try {
      setError(null);
      await documentsApi.deleteDoc(docId, activeToken);
      await fetchDocs();
      if (onDataUpdated) onDataUpdated();
    } catch (err: any) {
      setError(`Chyba při mazání: ${err?.message || err}`);
    }
  };

  return (
    <div className="bg-slate-800 border border-slate-700 rounded-xl p-6 space-y-4 shadow-lg">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-slate-700 pb-4">
        <div>
          <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
            📁 Podklady a dokumenty k plavbě
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Nahrajte soubory, ZIP archiv, složku (PDF, Excel, Word, CSV) nebo uložte referenční odkaz.
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <label className="px-3.5 py-2 bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold rounded-lg cursor-pointer transition shadow flex items-center gap-1.5">
            <span>📤 Nahrát soubory / ZIP</span>
            <input
              type="file"
              multiple
              onChange={handleFolderOrFilesUpload}
              className="hidden"
              disabled={uploading}
            />
          </label>

          <label className="px-3.5 py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold rounded-lg cursor-pointer transition shadow flex items-center gap-1.5">
            <span>📂 Nahrát celou složku</span>
            <input
              type="file"
              // @ts-ignore
              webkitdirectory="true"
              directory="true"
              multiple
              onChange={handleFolderOrFilesUpload}
              className="hidden"
              disabled={uploading}
            />
          </label>

          <button
            type="button"
            onClick={() => setShowAddUrl(!showAddUrl)}
            className="px-3.5 py-2 bg-slate-700 hover:bg-slate-600 text-slate-200 text-xs font-semibold rounded-lg transition shadow flex items-center gap-1.5"
          >
            <span>🌐 Internetový odkaz</span>
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="bg-red-950/50 border border-red-800/70 rounded-lg p-3 text-red-200 text-xs">
          {error}
        </div>
      )}

      {notice && (
        <div className="bg-blue-950/40 border border-blue-800/60 rounded-lg p-3 text-blue-200 text-xs">
          {notice}
        </div>
      )}

      {uploading && (
        <div className="bg-blue-950/40 border border-blue-800/60 rounded-lg p-3 text-blue-300 text-xs flex items-center gap-2 animate-pulse">
          <span>⏳ Nahrávám podklady k plavbě...</span>
        </div>
      )}

      {showAddUrl && (
        <form onSubmit={handleAddUrl} className="bg-slate-900 border border-slate-700 rounded-lg p-4 space-y-3">
          <label className="block text-xs font-medium text-slate-300">
            Internetový odkaz na itinerář / podklady (HTTP/HTTPS, ukládá se jako záložka):
          </label>
          <div className="flex flex-col sm:flex-row gap-2">
            <input
              type="url"
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
              placeholder="https://..."
              className="flex-1 bg-slate-800 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-slate-100 focus:outline-none"
              required
            />
            <button
              type="submit"
              disabled={uploading}
              className="px-4 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white font-semibold text-xs rounded-lg transition"
            >
              Uložit odkaz
            </button>
          </div>
        </form>
      )}

      {loading && documents.length === 0 ? (
        <p className="text-xs text-slate-400 py-2">Načítám dokumenty...</p>
      ) : documents.length === 0 ? (
        <p className="text-xs text-slate-500 italic py-2">
          Zatím nebyly nahrány žádné podklady k této plavbě.
        </p>
      ) : (
        <div className="space-y-3">
          {documents.map((doc) => (
            <div
              key={doc.id}
              className="bg-slate-900/80 border border-slate-700/80 rounded-xl p-4 flex flex-col gap-2 hover:border-slate-600 transition"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3 min-w-0">
                  <span className="text-xl shrink-0">
                    {doc.doc_type === 'url' ? '🌐' : doc.doc_type === 'folder' ? '📁' : '📄'}
                  </span>
                  <div className="min-w-0">
                    <h3 className="text-sm font-semibold text-slate-200 truncate">{doc.title}</h3>
                    <p className="text-[11px] text-slate-400 font-mono truncate">
                      {doc.url || doc.title || 'Nahraný soubor'}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <span
                    className={`px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider rounded ${
                      doc.ai_status === 'completed'
                        ? 'bg-emerald-950 text-emerald-300 border border-emerald-800/50'
                        : doc.ai_status === 'processing'
                        ? 'bg-blue-950 text-blue-300 border border-blue-800/50 animate-pulse'
                        : doc.ai_status === 'error'
                        ? 'bg-red-950 text-red-300 border border-red-800/50'
                        : 'bg-slate-800 text-slate-400'
                    }`}
                  >
                    {doc.ai_status === 'completed'
                      ? '✅ Zanalyzováno'
                      : doc.ai_status === 'processing'
                      ? '⚡ Analýza...'
                      : doc.ai_status === 'error'
                      ? '❌ Chyba'
                      : '⏳ Uloženo'}
                  </span>

                  {doc.doc_type !== 'url' && (
                    <button
                      type="button"
                      onClick={() => handleAnalyzeDoc(doc.id)}
                      className="px-2 py-1 bg-purple-900/50 hover:bg-purple-800 text-purple-200 text-xs font-semibold rounded border border-purple-700/40 transition"
                      title="Spustit AI analýzu souboru"
                    >
                      🤖 Spustit AI
                    </button>
                  )}

                  <button
                    type="button"
                    onClick={() => handleDeleteDoc(doc.id)}
                    className="p-1 text-slate-400 hover:text-red-400 transition"
                    title="Smazat podklad"
                  >
                    🗑️
                  </button>
                </div>
              </div>

              {doc.ai_summary && (
                <div className="mt-2 p-3 bg-slate-950/80 rounded-lg border border-slate-700/60 space-y-1 text-xs text-slate-200">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-slate-400 border-b border-slate-800 pb-1 mb-1.5">
                    <span>📊 Souhrn analýzy:</span>
                    <span className="font-mono">{doc.created_at ? new Date(doc.created_at).toLocaleString('cs-CZ') : ''}</span>
                  </div>
                  <div className="font-mono text-slate-300 whitespace-pre-wrap leading-relaxed">
                    {doc.ai_summary}
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
