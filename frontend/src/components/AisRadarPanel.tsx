'use client';

import { useMemo, useState } from 'react';
import Link from 'next/link';
import { AisLiveFeed, AisLiveVessel } from '@/lib/api';

type RadarFilter = 'all' | 'external' | 'onboard' | 'fleet' | 'danger';

interface AisRadarPanelProps {
  feed: AisLiveFeed | null;
  loading: boolean;
  includeExternal: boolean;
  onToggleExternal: (next: boolean) => void;
  onRefresh: () => void;
  onFocusVessel: (vessel: AisLiveVessel) => void;
  onClose: () => void;
}

function sourceBadge(source: string): { label: string; cls: string } {
  if (source === 'fleet') {
    return { label: 'Flotila', cls: 'bg-purple-950/70 border-purple-500/40 text-purple-200' };
  }
  if (source === 'openwaters' || source === 'aishub') {
    return { label: 'Živý AIS', cls: 'bg-teal-950/70 border-teal-500/40 text-teal-200' };
  }
  return { label: 'Palubní', cls: 'bg-sky-950/70 border-sky-500/40 text-sky-200' };
}

function formatAge(ts?: string | null): string {
  if (!ts) return '';
  let formatted = ts.includes('T') ? ts : ts.replace(' ', 'T');
  if (!formatted.endsWith('Z') && !/[+-]\d{2}:\d{2}$/.test(formatted)) {
    formatted += 'Z';
  }
  const d = new Date(formatted);
  if (isNaN(d.getTime())) return '';
  const diffMin = Math.max(0, Math.round((Date.now() - d.getTime()) / 60000));
  if (diffMin < 1) return 'teď';
  if (diffMin < 60) return `před ${diffMin} min`;
  const h = Math.floor(diffMin / 60);
  return `před ${h} h`;
}

export default function AisRadarPanel({
  feed,
  loading,
  includeExternal,
  onToggleExternal,
  onRefresh,
  onFocusVessel,
  onClose,
}: AisRadarPanelProps) {
  const [filter, setFilter] = useState<RadarFilter>('all');

  const allVessels = useMemo(() => {
    if (!feed) return [];
    const combined = [...feed.ais_targets, ...feed.fleet_targets, ...feed.external_targets];
    return combined.sort((a, b) => {
      if (a.is_danger !== b.is_danger) return a.is_danger ? -1 : 1;
      const da = a.distance_nm ?? 999999;
      const db = b.distance_nm ?? 999999;
      if (da !== db) return da - db;
      return (a.name || a.mmsi).localeCompare(b.name || b.mmsi);
    });
  }, [feed]);

  const dangerVessels = useMemo(() => allVessels.filter((v) => v.is_danger), [allVessels]);

  const filteredVessels = useMemo(() => {
    if (filter === 'all') return allVessels;
    if (filter === 'danger') return dangerVessels;
    if (filter === 'fleet') return allVessels.filter((v) => v.source === 'fleet');
    if (filter === 'external') return allVessels.filter((v) => v.source === 'openwaters' || v.source === 'aishub');
    return allVessels.filter((v) => v.source !== 'fleet' && v.source !== 'openwaters' && v.source !== 'aishub');
  }, [allVessels, dangerVessels, filter]);

  return (
    <div className="w-full lg:w-96 bg-slate-900 border-t lg:border-l border-slate-700 flex flex-col flex-shrink-0 h-[460px] lg:h-full relative z-10">
      {/* Header */}
      <div className="p-3 border-b border-slate-700 flex items-center justify-between gap-2 bg-slate-900">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-sm font-bold text-teal-300 truncate">📡 AIS &amp; Flotila Radar</span>
          <span className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] font-mono text-slate-300">
            {allVessels.length}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-50 border border-slate-700 text-[11px] text-slate-200 font-semibold"
            title="Obnovit okolní lodě"
          >
            {loading ? '…' : '↻'}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="text-xs text-slate-400 hover:text-slate-100 px-1"
            aria-label="Zavřít AIS radar"
          >
            ✕
          </button>
        </div>
      </div>

      {/* CPA/TCPA danger alert banner */}
      {dangerVessels.length > 0 && (
        <div role="alert" className="bg-red-950/85 border-b border-red-600/70 px-3 py-2 space-y-1.5">
          <div className="text-[11px] font-bold text-red-200 flex items-center gap-1.5">
            ⚠️ Kolizní varování CPA / TCPA ({dangerVessels.length})
          </div>
          {dangerVessels.slice(0, 3).map((v) => (
            <div key={v.id} className="flex items-center justify-between gap-2 text-[11px] text-red-100">
              <span className="truncate font-medium">
                {v.name || `MMSI ${v.mmsi}`} · CPA {v.cpa?.toFixed(2)} NM / {v.tcpa?.toFixed(0)} min
              </span>
              <button
                type="button"
                onClick={() => onFocusVessel(v)}
                className="px-2 py-0.5 rounded bg-red-600 hover:bg-red-500 text-white text-[10px] font-bold shrink-0"
              >
                🎯 Zaměřit
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Controls & filters */}
      <div className="px-3 py-2 border-b border-slate-800 space-y-2">
        <div className="flex items-center justify-between gap-2 text-[11px]">
          <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={includeExternal}
              onChange={(e) => onToggleExternal(e.target.checked)}
              className="accent-teal-500"
            />
            <span>Živý internetový AIS ({feed?.external_provider || 'openwaters'})</span>
          </label>
          {feed && !feed.external_enabled && (
            <span className="text-[10px] text-amber-300">vypnuto</span>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          {([
            ['all', `Vše (${allVessels.length})`],
            ['external', `🌐 Živý (${feed?.external_targets.length || 0})`],
            ['onboard', `📡 Palubní (${feed?.ais_targets.length || 0})`],
            ['fleet', `⛵ Flotila (${feed?.fleet_targets.length || 0})`],
            ['danger', `⚠️ Kolize (${dangerVessels.length})`],
          ] as [RadarFilter, string][]).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setFilter(id)}
              className={`px-2 py-1 rounded text-[10px] font-semibold border transition ${
                filter === id
                  ? id === 'danger'
                    ? 'bg-red-600 border-red-400 text-white'
                    : 'bg-teal-600 border-teal-400 text-white'
                  : 'bg-slate-800 border-slate-700 text-slate-300 hover:bg-slate-700'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* Vessels list */}
      <div className="flex-1 overflow-y-auto p-3 space-y-2 min-h-0">
        {loading && allVessels.length === 0 ? (
          <p className="text-xs text-slate-400 text-center py-6">Načítám okolní lodě…</p>
        ) : filteredVessels.length === 0 ? (
          <div className="text-center py-8 space-y-1.5 text-slate-400">
            <p className="text-xs font-medium">V zobrazené oblasti nejsou žádné lodě.</p>
            <p className="text-[10px] text-slate-500">
              Přibližte mapu na pobřeží (zoom ≥ 6) nebo připojte palubní AIS / Signal K.
            </p>
          </div>
        ) : (
          filteredVessels.map((v) => {
            const badge = sourceBadge(v.source);
            return (
              <div
                key={v.id}
                onClick={() => onFocusVessel(v)}
                className={`rounded-lg border p-2.5 text-xs cursor-pointer transition space-y-1 ${
                  v.is_danger
                    ? 'bg-red-950/40 border-red-500/70 hover:bg-red-950/60'
                    : 'bg-slate-800/60 border-slate-700/70 hover:border-teal-500/60 hover:bg-slate-800'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="font-bold text-slate-100 truncate">
                      {v.is_danger ? '⚠️ ' : ''}{v.name || `MMSI ${v.mmsi}`}
                      {v.flag ? <span className="ml-1.5 text-[10px] font-mono text-slate-400">{v.flag}</span> : null}
                    </div>
                    <div className="text-[10px] text-slate-400 font-mono truncate">
                      {v.mmsi}{v.ship_type ? ` · ${v.ship_type}` : ''}
                    </div>
                  </div>
                  <span className={`px-1.5 py-0.5 rounded border text-[9px] font-bold shrink-0 ${badge.cls}`}>
                    {badge.label}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[10px] font-mono text-slate-300">
                  <span>{typeof v.speed === 'number' ? `${v.speed.toFixed(1)} kn` : '-- kn'}</span>
                  <span>{typeof v.course === 'number' ? `${v.course.toFixed(0)}°` : '--°'}</span>
                  {typeof v.distance_nm === 'number' && (
                    <span className="text-teal-300">{v.distance_nm.toFixed(1)} NM</span>
                  )}
                  {v.timestamp && <span className="text-slate-500">{formatAge(v.timestamp)}</span>}
                </div>

                {(typeof v.cpa === 'number' || v.destination || v.public_url) && (
                  <div className="flex flex-wrap items-center justify-between gap-1 pt-0.5 text-[10px]">
                    <div className="flex flex-wrap items-center gap-2">
                      {typeof v.cpa === 'number' && typeof v.tcpa === 'number' && v.tcpa >= 0 && (
                        <span className={`font-mono font-semibold ${v.is_danger ? 'text-red-300' : 'text-slate-400'}`}>
                          CPA {v.cpa.toFixed(2)} NM · {v.tcpa.toFixed(0)} min
                        </span>
                      )}
                      {v.destination && (
                        <span className="text-slate-400 truncate max-w-[140px]">→ {v.destination}</span>
                      )}
                    </div>
                    {v.public_url && (
                      <Link
                        href={v.public_url}
                        onClick={(e) => e.stopPropagation()}
                        className="text-purple-300 hover:text-purple-200 underline font-semibold"
                      >
                        Deník →
                      </Link>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Footer / Attribution */}
      <div className="px-3 py-2 border-t border-slate-800 bg-slate-950/60 text-[10px] text-slate-500 space-y-0.5">
        <div className="flex items-center justify-between gap-2">
          <span>Zdroj AIS dat</span>
          <span className="font-mono text-slate-400">
            {feed?.updated_at ? `akt. ${formatAge(feed.updated_at)}` : '—'}
          </span>
        </div>
        {feed && feed.attribution.length > 0 ? (
          <p className="text-[9px] text-slate-500 leading-snug">{feed.attribution.join(' · ')}</p>
        ) : (
          <p className="text-[9px] text-slate-600">Palubní Signal K / AIS-catcher + Polarita Flotila</p>
        )}
      </div>
    </div>
  );
}
