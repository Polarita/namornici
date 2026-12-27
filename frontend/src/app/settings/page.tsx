'use client';
import { appPath } from '@/lib/paths';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { modulesApi, authApi, aiApi, routesApi, AiStatusResponse, RoutingProvider, UserProfile } from '@/lib/api';
import { useTranslation, Language } from '@/lib/i18n';
import Navbar from '@/components/Navbar';

interface Module {
  id: string;
  name: string;
  slug: string;
  version: string;
  description: string;
  icon: string;
  is_active: boolean;
  is_installed: boolean;
}

export default function SettingsPage() {
  const { t, lang: language, changeLanguage } = useTranslation();

  const [modules, setModules] = useState<Module[]>([]);
  const [aiStatus, setAiStatus] = useState<AiStatusResponse | null>(null);
  const [routingProviders, setRoutingProviders] = useState<RoutingProvider[]>([]);
  const [statusRefreshing, setStatusRefreshing] = useState(false);
  const [loading, setLoading] = useState(true);
  const [isAdmin, setIsAdmin] = useState(false);
  const [theme, setTheme] = useState<'dark' | 'light'>('dark');
  const [notifications, setNotifications] = useState(true);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Public profile & social links
  const [profileHandle, setProfileHandle] = useState('');
  const [profileFullName, setProfileFullName] = useState('');
  const [profileHomePort, setProfileHomePort] = useState('');
  const [profileBio, setProfileBio] = useState('');
  const [travelerMode, setTravelerMode] = useState<'sailor' | 'traveler'>('sailor');
  const [youtubeUrl, setYoutubeUrl] = useState('');
  const [facebookUrl, setFacebookUrl] = useState('');
  const [instagramUrl, setInstagramUrl] = useState('');
  const [websiteUrl, setWebsiteUrl] = useState('');
  const [webhookUrl, setWebhookUrl] = useState('');
  const [profileAvatarUrl, setProfileAvatarUrl] = useState<string | null>(null);
  const [avatarUploading, setAvatarUploading] = useState(false);
  const [profileSaving, setProfileSaving] = useState(false);
  const [profileMsg, setProfileMsg] = useState<string | null>(null);
  const [profileErr, setProfileErr] = useState<string | null>(null);
  const [copiedProfileUrl, setCopiedProfileUrl] = useState(false);

  const [mounted, setMounted] = useState(false);
  const [token, setToken] = useState<string | null>(null);

  useEffect(() => {
    setMounted(true);
    setToken(localStorage.getItem('token'));
    const savedTheme = localStorage.getItem('logbook_theme');
    if (savedTheme === 'light' || savedTheme === 'dark') {
      setTheme(savedTheme);
    }
    const savedNotif = localStorage.getItem('logbook_notifications');
    if (savedNotif === 'false') {
      setNotifications(false);
    }
  }, []);

  const hydrateProfile = (me: UserProfile) => {
    setProfileAvatarUrl(me.avatar_url || null);
    setProfileHandle(me.handle ? String(me.handle).replace(/^@+/, '') : '');
    setProfileFullName(me.full_name || '');
    setProfileHomePort(me.home_port || '');
    setProfileBio(me.bio || '');
    setTravelerMode(me.traveler_mode === 'traveler' ? 'traveler' : 'sailor');
    const links = me.social_links || {};
    setYoutubeUrl(links.youtube_url || '');
    setFacebookUrl(links.facebook_url || '');
    setInstagramUrl(links.instagram_url || '');
    setWebsiteUrl(links.website_url || '');
    setWebhookUrl(links.webhook_url || '');
  };

  const cleanHandle = profileHandle.trim().replace(/^@+/, '').toLowerCase();
  const profilePreviewUrl = cleanHandle
    ? `https://denik.namornici.online/@${cleanHandle}`
    : 'https://denik.namornici.online/@vas-handle';

  const handleCopyProfileUrl = () => {
    if (!cleanHandle) return;
    const url = profilePreviewUrl;
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(url).catch(() => {});
    }
    setCopiedProfileUrl(true);
    setTimeout(() => setCopiedProfileUrl(false), 2500);
  };

  const handleAvatarChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || !token) return;
    setAvatarUploading(true);
    setProfileErr(null);
    setProfileMsg(null);
    try {
      const updated = await authApi.uploadAvatar(file, token);
      hydrateProfile(updated);
      setProfileAvatarUrl(updated.avatar_url ? `${updated.avatar_url}?t=${Date.now()}` : null);
      setProfileMsg('✅ Logo / avatar profilu bylo nahráno.');
      setTimeout(() => setProfileMsg(null), 4000);
    } catch (err: any) {
      setProfileErr(err?.message || 'Nepodařilo se nahrát logo/avatar.');
    } finally {
      setAvatarUploading(false);
    }
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    setProfileSaving(true);
    setProfileMsg(null);
    setProfileErr(null);
    try {
      const updated = await authApi.updateProfile(
        {
          full_name: profileFullName.trim() || null,
          handle: cleanHandle || null,
          home_port: profileHomePort.trim() || null,
          bio: profileBio.trim() || null,
          traveler_mode: travelerMode,
          social_links: {
            youtube_url: youtubeUrl.trim() || null,
            facebook_url: facebookUrl.trim() || null,
            instagram_url: instagramUrl.trim() || null,
            website_url: websiteUrl.trim() || null,
            webhook_url: webhookUrl.trim() || null,
          },
        },
        token,
      );
      hydrateProfile(updated);
      setProfileMsg('✅ Veřejný profil a sociální odkazy byly uloženy.');
      setTimeout(() => setProfileMsg(null), 4000);
    } catch (err: any) {
      setProfileErr(err?.message || 'Nepodařilo se uložit profil.');
    } finally {
      setProfileSaving(false);
    }
  };

  const fetchSettingsData = async () => {
    if (!mounted || !token) return;
    setLoading(true);
    try {
      const [me, modList, aiInfo, routeProv] = await Promise.all([
        authApi.getMe(token).catch(() => null),
        modulesApi.list(token),
        aiApi.getStatus(token).catch(() => null),
        routesApi.providers(token).then((r) => r?.providers || []).catch(() => [] as RoutingProvider[]),
      ]);
      setIsAdmin(me?.role === 'admin');
      if (me) {
        hydrateProfile(me);
      }
      setModules(modList as Module[]);
      setAiStatus(aiInfo);
      setRoutingProviders(routeProv);
    } catch (err: any) {
      setErrorMsg(err?.message || 'Nepodařilo se načíst nastavení modulů.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (mounted && token) {
      fetchSettingsData();
    }
  }, [mounted, token]);

  const handleRefreshRuntimeStatus = async () => {
    if (!token) return;
    setStatusRefreshing(true);
    try {
      const [aiInfo, routeProv] = await Promise.all([
        aiApi.getStatus(token, true).catch(() => null),
        routesApi.providers(token).then((r) => r?.providers || []).catch(() => [] as RoutingProvider[]),
      ]);
      setAiStatus(aiInfo);
      setRoutingProviders(routeProv);
    } finally {
      setStatusRefreshing(false);
    }
  };

  const handleToggleModule = async (mod: Module) => {
    if (!token || !isAdmin) return;
    setErrorMsg(null);
    try {
      if (!mod.is_installed) {
        await modulesApi.install(mod.id, token);
      }
      if (mod.is_active) {
        await modulesApi.deactivate(mod.id, token);
      } else {
        await modulesApi.activate(mod.id, token);
      }
      await fetchSettingsData();
    } catch (err: any) {
      setErrorMsg(err?.message || 'Chyba při změně nastavení modulu.');
    }
  };

  const handleSavePreferences = () => {
    localStorage.setItem('logbook_theme', theme);
    localStorage.setItem('logbook_notifications', String(notifications));
    setStatusMsg(t('settings.saved_alert'));
    setTimeout(() => setStatusMsg(null), 4000);
  };

  const clearSession = () => {
    localStorage.removeItem('token');
    localStorage.removeItem('refresh_token');
    localStorage.removeItem('selectedVesselId');
    localStorage.removeItem('selectedLogbookId');
  };

  const handleLogout = () => {
    clearSession();
    window.location.href = appPath('/');
  };

  const handleDeleteAccount = async () => {
    if (!token || !confirm(t('settings.delete_confirm'))) return;
    try {
      await authApi.deleteAccount(token);
      clearSession();
      window.location.href = appPath('/');
    } catch (err: any) {
      setErrorMsg(`Chyba: ${err?.message || 'Neznámá chyba'}`);
    }
  };

  if (!mounted) {
    return <div className="min-h-screen bg-slate-900" />;
  }

  if (!token) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
        <Navbar />
        <main className="flex-1 flex flex-col items-center justify-center p-6 gap-4 text-center">
          <p className="text-slate-300">Pro zobrazení nastavení se musíte přihlásit.</p>
          <Link href="/login" className="px-5 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-sm font-semibold transition">
            Přihlásit se
          </Link>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 font-sans">
      <Navbar />

      <main className="p-6 max-w-2xl mx-auto space-y-6">
        <div className="border-b border-slate-800 pb-4">
          <h1 className="text-2xl font-bold text-slate-100">{t('settings.title')}</h1>
        </div>

        {errorMsg && (
          <div role="alert" className="p-3 bg-red-950/60 border border-red-800 rounded-lg text-red-200 text-sm">
            {errorMsg}
          </div>
        )}

        {statusMsg && (
          <div className="p-3 bg-emerald-950/60 border border-emerald-800 rounded-lg text-emerald-200 text-sm">
            {statusMsg}
          </div>
        )}

        <section className="bg-slate-900 rounded-xl p-6 border border-slate-800 shadow space-y-5">
          <div>
            <h2 className="text-slate-100 font-semibold flex items-center gap-2">
              🪪 Veřejný profil, @handle &amp; Sociální sítě
            </h2>
            <p className="text-xs text-slate-400 mt-1">
              Nastavte si veřejnou portálovou stránku pro sdílení cest a odkazů pro Njořðr AI Studio.
            </p>
          </div>

          {profileErr && (
            <div role="alert" className="p-3 bg-red-950/60 border border-red-800 rounded-lg text-red-200 text-xs">
              {profileErr}
            </div>
          )}

          {profileMsg && (
            <div className="p-3 bg-emerald-950/60 border border-emerald-800 rounded-lg text-emerald-200 text-xs">
              {profileMsg}
            </div>
          )}

          <form onSubmit={handleSaveProfile} className="space-y-4">
            <div className="flex items-center gap-4 pb-3 border-b border-slate-800">
              {profileAvatarUrl ? (
                <img
                  src={profileAvatarUrl}
                  alt="Logo / avatar kapitána"
                  className="w-16 h-16 rounded-2xl object-cover border border-cyan-400/40 bg-slate-950 shrink-0"
                />
              ) : (
                <div className="w-16 h-16 rounded-2xl bg-slate-800 border border-slate-700 flex items-center justify-center text-2xl shrink-0">
                  {travelerMode === 'traveler' ? '🧭' : '⛵'}
                </div>
              )}
              <div className="space-y-1.5">
                <div className="text-xs font-semibold text-slate-200">Logo / avatar veřejného profilu</div>
                <label className="inline-flex items-center gap-2 px-3 py-1.5 bg-slate-800 hover:bg-slate-700 border border-slate-700 rounded-lg text-xs font-medium text-cyan-200 cursor-pointer transition">
                  <span>{avatarUploading ? 'Nahrávám…' : '📤 Nahrát PNG / JPG / WEBP'}</span>
                  <input
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    onChange={handleAvatarChange}
                    disabled={avatarUploading}
                    className="hidden"
                  />
                </label>
                <p className="text-[11px] text-slate-500">Max 5 MB, automaticky zmenšeno na max 512×512 px.</p>
              </div>
            </div>

            <div className="space-y-2">
              <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider">
                Veřejný @handle
              </label>
              <div className="flex items-center bg-slate-800 border border-slate-700 rounded-lg overflow-hidden focus-within:ring-2 focus-within:ring-cyan-500">
                <span className="px-3 py-2.5 text-slate-400 bg-slate-800/80 border-r border-slate-700 text-sm font-mono">@</span>
                <input
                  type="text"
                  value={profileHandle}
                  onChange={(e) => setProfileHandle(e.target.value.replace(/^@+/, '').replace(/[^a-zA-Z0-9_-]/g, ''))}
                  placeholder="kapitan-jan"
                  className="flex-1 px-3 py-2.5 bg-transparent text-slate-100 text-sm focus:outline-none font-mono"
                  maxLength={40}
                />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-2">
                <span className="text-xs font-mono text-cyan-300 break-all">{profilePreviewUrl}</span>
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    disabled={!cleanHandle}
                    onClick={handleCopyProfileUrl}
                    className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 disabled:opacity-40 border border-slate-700 rounded text-xs text-slate-200 transition"
                  >
                    {copiedProfileUrl ? '✅ Zkopírováno' : '📋 Kopírovat odkaz'}
                  </button>
                  {cleanHandle && (
                    <a
                      href={appPath(`/@${cleanHandle}`)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="px-2.5 py-1 bg-cyan-600/20 hover:bg-cyan-600/30 border border-cyan-500/40 rounded text-xs text-cyan-200 transition"
                    >
                      Otevřít ↗
                    </a>
                  )}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Zobrazované jméno</label>
                <input
                  type="text"
                  value={profileFullName}
                  onChange={(e) => setProfileFullName(e.target.value)}
                  placeholder="Např. Jan Novák"
                  className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Domovský přístav / město</label>
                <input
                  type="text"
                  value={profileHomePort}
                  onChange={(e) => setProfileHomePort(e.target.value)}
                  placeholder="Např. Split / Praha"
                  className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-400 mb-1">Bio / O mně</label>
              <textarea
                rows={3}
                value={profileBio}
                onChange={(e) => setProfileBio(e.target.value)}
                placeholder="Krátké představení pro návštěvníky vašeho veřejného profilu..."
                className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-400 mb-2">Režim profilu</label>
              <div className="flex gap-3">
                <button
                  type="button"
                  onClick={() => setTravelerMode('sailor')}
                  className={`flex-1 px-4 py-2.5 rounded-lg border text-sm font-semibold transition ${
                    travelerMode === 'sailor'
                      ? 'bg-cyan-600/30 border-cyan-500 text-cyan-100'
                      : 'bg-slate-800 border-slate-700 text-slate-300 hover:border-slate-600'
                  }`}
                >
                  ⛵ Námořník
                </button>
                <button
                  type="button"
                  onClick={() => setTravelerMode('traveler')}
                  className={`flex-1 px-4 py-2.5 rounded-lg border text-sm font-semibold transition ${
                    travelerMode === 'traveler'
                      ? 'bg-orange-600/30 border-orange-500 text-orange-100'
                      : 'bg-slate-800 border-slate-700 text-slate-300 hover:border-slate-600'
                  }`}
                >
                  🧭 Cestovatel
                </button>
              </div>
            </div>

            <div className="pt-2 border-t border-slate-800 space-y-3">
              <h3 className="text-xs font-semibold text-slate-300 uppercase tracking-wider">Sociální sítě &amp; Webhook</h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs text-slate-400 mb-1">YouTube kanál</label>
                  <input
                    type="url"
                    value={youtubeUrl}
                    onChange={(e) => setYoutubeUrl(e.target.value)}
                    placeholder="https://youtube.com/@..."
                    className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Facebook</label>
                  <input
                    type="url"
                    value={facebookUrl}
                    onChange={(e) => setFacebookUrl(e.target.value)}
                    placeholder="https://facebook.com/..."
                    className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Instagram</label>
                  <input
                    type="url"
                    value={instagramUrl}
                    onChange={(e) => setInstagramUrl(e.target.value)}
                    placeholder="https://instagram.com/..."
                    className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Web / Blog</label>
                  <input
                    type="url"
                    value={websiteUrl}
                    onChange={(e) => setWebsiteUrl(e.target.value)}
                    placeholder="https://..."
                    className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>
              </div>
              <div>
                <label className="block text-xs text-slate-400 mb-1">Webhook URL (Make / n8n / Discord)</label>
                <input
                  type="url"
                  value={webhookUrl}
                  onChange={(e) => setWebhookUrl(e.target.value)}
                  placeholder="https://hook.eu1.make.com/..."
                  className="w-full px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500 font-mono"
                />
                <p className="text-[11px] text-slate-500 mt-1">
                  Používá se při odeslání hotových příspěvků z AI Studia přes tlačítko „Odeslat na Webhook“.
                </p>
              </div>
            </div>

            <button
              type="submit"
              disabled={profileSaving}
              className="w-full px-4 py-2.5 bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white rounded-lg font-semibold text-sm transition shadow-lg shadow-cyan-500/15"
            >
              {profileSaving ? 'Ukládám profil…' : 'Uložit profil a sociální odkazy'}
            </button>
          </form>
        </section>

        <section className="bg-slate-900 rounded-xl p-6 border border-slate-800 shadow">
          <h2 className="text-slate-100 font-semibold mb-4 flex items-center gap-2">{t('settings.lang_title')}</h2>
          <select
            value={language}
            onChange={(e) => changeLanguage(e.target.value as Language)}
            className="w-full px-4 py-2.5 bg-slate-800 border border-slate-700 rounded-lg text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
          >
            <option value="cs">Čeština</option>
            <option value="en">English</option>
          </select>
        </section>

        <section className="bg-slate-900 rounded-xl p-6 border border-slate-800 shadow">
          <h2 className="text-slate-100 font-semibold mb-4 flex items-center gap-2">{t('settings.theme_title')}</h2>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={() => setTheme('dark')}
              className={`flex-1 px-4 py-3 rounded-lg border font-medium text-sm transition ${
                theme === 'dark'
                  ? 'bg-blue-600 border-blue-500 text-white shadow-lg shadow-blue-500/15'
                  : 'bg-slate-800 border-slate-700 text-slate-300 hover:border-slate-600'
              }`}
            >
              {t('settings.theme_dark')}
            </button>
            <button
              type="button"
              onClick={() => setTheme('light')}
              className={`flex-1 px-4 py-3 rounded-lg border font-medium text-sm transition ${
                theme === 'light'
                  ? 'bg-blue-600 border-blue-500 text-white shadow-lg shadow-blue-500/15'
                  : 'bg-slate-800 border-slate-700 text-slate-300 hover:border-slate-600'
              }`}
            >
              {t('settings.theme_light')}
            </button>
          </div>
          <p className="text-xs text-slate-500 mt-2">
            Předvolba se ukládá lokálně v prohlížeči.
          </p>
        </section>

        <section className="bg-slate-900 rounded-xl p-6 border border-slate-800 shadow">
          <h2 className="text-slate-100 font-semibold mb-4 flex items-center gap-2">{t('settings.notif_title')}</h2>
          <label className="flex items-center gap-3 cursor-pointer">
            <input
              type="checkbox"
              checked={notifications}
              onChange={(e) => setNotifications(e.target.checked)}
              className="w-5 h-5 rounded bg-slate-800 border-slate-600 text-blue-600 focus:ring-blue-500/40"
            />
            <span className="text-slate-300 text-sm">{t('settings.notif_desc')}</span>
          </label>
        </section>

        <section className="bg-slate-900 rounded-xl p-6 border border-slate-800 shadow space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-slate-100 font-semibold flex items-center gap-2">{t('settings.system_status_title')}</h2>
            <button
              type="button"
              onClick={handleRefreshRuntimeStatus}
              disabled={statusRefreshing || loading}
              className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 border border-slate-700 rounded-lg text-xs font-medium text-slate-200 transition"
            >
              {statusRefreshing ? 'Obnovuji…' : '🔄 Obnovit'}
            </button>
          </div>

          {loading ? (
            <p className="text-slate-400 text-sm">{t('common.loading')}</p>
          ) : (
            <>
              <div className="bg-slate-800/60 border border-slate-700/70 rounded-lg p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-slate-100">🤖 Lokální AI Bridge</h3>
                    <p className="text-xs text-slate-400">Host-side bridge pro Njořðr AI, briefingy, analýzu tras a hlasový přepis.</p>
                  </div>
                  {aiStatus ? (
                    <span
                      className={`px-2.5 py-1 rounded-full text-[11px] font-medium border ${
                        aiStatus.ai_enabled && aiStatus.bridge_ok
                          ? 'bg-emerald-950/60 border-emerald-700/60 text-emerald-300'
                          : aiStatus.ai_enabled
                            ? 'bg-amber-950/60 border-amber-700/60 text-amber-300'
                            : 'bg-slate-900 border-slate-700 text-slate-400'
                      }`}
                    >
                      {aiStatus.ai_enabled && aiStatus.bridge_ok
                        ? `Aktivní (${aiStatus.provider})`
                        : aiStatus.ai_enabled
                          ? `Problém${aiStatus.bridge_error ? ` (${aiStatus.bridge_error})` : ''}`
                          : 'Vypnuto'}
                    </span>
                  ) : (
                    <span className="px-2.5 py-1 rounded-full text-[11px] font-medium border bg-slate-900 border-slate-700 text-slate-400">
                      Nedostupné
                    </span>
                  )}
                </div>

                {aiStatus && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs pt-1">
                    <div className="bg-slate-900/70 border border-slate-700/50 rounded-md p-2.5 flex items-center justify-between">
                      <span className="text-slate-400">Přihlášení</span>
                      <span className={aiStatus.logged_in ? 'text-emerald-300 font-medium' : 'text-amber-300 font-medium'}>
                        {aiStatus.logged_in ? 'OK' : 'Nepřihlášeno'}
                      </span>
                    </div>
                    <div className="bg-slate-900/70 border border-slate-700/50 rounded-md p-2.5 flex items-center justify-between">
                      <span className="text-slate-400">Hlasový přepis (ffmpeg)</span>
                      <span className={aiStatus.ffmpeg ? 'text-emerald-300 font-medium' : 'text-amber-300 font-medium'}>
                        {aiStatus.ffmpeg ? 'Aktivní' : 'Nedostupný'}
                      </span>
                    </div>
                    <div className="bg-slate-900/70 border border-slate-700/50 rounded-md p-2.5 flex items-center justify-between gap-2">
                      <span className="text-slate-400">Výchozí model</span>
                      <span className="font-mono text-[11px] text-slate-200 truncate">{aiStatus.models.default}</span>
                    </div>
                    <div className="bg-slate-900/70 border border-slate-700/50 rounded-md p-2.5 flex items-center justify-between gap-2">
                      <span className="text-slate-400">Komplexní model</span>
                      <span className="font-mono text-[11px] text-slate-200 truncate">{aiStatus.models.complex}</span>
                    </div>
                    <div className="bg-slate-900/70 border border-slate-700/50 rounded-md p-2.5 flex items-center justify-between">
                      <span className="text-slate-400">Rate-limit (obecné / hlas)</span>
                      <span className="font-mono text-[11px] text-slate-200">
                        {aiStatus.rate_limits.general_per_hour}/h · {aiStatus.rate_limits.voice_per_hour}/h
                      </span>
                    </div>
                    <div className="bg-slate-900/70 border border-slate-700/50 rounded-md p-2.5 flex items-center justify-between">
                      <span className="text-slate-400">Veřejná registrace</span>
                      <span className={aiStatus.public_registration_enabled ? 'text-amber-300 font-medium' : 'text-emerald-300 font-medium'}>
                        {aiStatus.public_registration_enabled ? 'Otevřena' : 'Uzamčena'}
                      </span>
                    </div>
                  </div>
                )}
              </div>

              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-100">🧭 Modulární routing motory</h3>
                  <div className="flex items-center gap-3 text-xs">
                    <Link href="/routes" className="text-cyan-400 hover:text-cyan-300 font-medium transition">
                      Otevřít Plánovač tras →
                    </Link>
                    <Link href="/help" className="text-slate-400 hover:text-slate-200 transition">
                      Nápověda →
                    </Link>
                  </div>
                </div>

                {routingProviders.length === 0 ? (
                  <p className="text-xs text-slate-400">Žádné informace o routing motorech nebyly vráceny.</p>
                ) : (
                  <div className="space-y-2.5">
                    {routingProviders.map((p) => (
                      <div
                        key={p.id}
                        className="bg-slate-800/60 border border-slate-700/70 rounded-lg p-4 space-y-2"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-semibold text-slate-100">{p.label}</span>
                            <span className="text-[10px] font-mono text-slate-400 bg-slate-900 border border-slate-700 px-1.5 py-0.5 rounded">
                              {p.id}
                            </span>
                          </div>
                          <span
                            className={`px-2 py-0.5 rounded-full text-[11px] font-medium border ${
                              p.available
                                ? 'bg-emerald-950/60 border-emerald-700/60 text-emerald-300'
                                : 'bg-slate-900 border-slate-700 text-slate-400'
                            }`}
                          >
                            {p.available ? 'Aktivní' : 'Nedostupný'}
                          </span>
                        </div>
                        <p className="text-xs text-slate-400">{p.description}</p>
                        <div className="flex flex-wrap gap-1.5 pt-0.5">
                          {p.capabilities?.land_avoidance && (
                            <span className="text-[10px] px-2 py-0.5 rounded-full bg-cyan-950/50 border border-cyan-700/40 text-cyan-200">
                              Vyhýbání pevnině
                            </span>
                          )}
                          {p.capabilities?.bathymetry_depth && (
                            <span className="text-[10px] px-2 py-0.5 rounded-full bg-blue-950/50 border border-blue-700/40 text-blue-200">
                              Hloubky/ponor
                            </span>
                          )}
                          {p.capabilities?.weather_polars && (
                            <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-950/50 border border-emerald-700/40 text-emerald-200">
                              ORC poláry &amp; vítr
                            </span>
                          )}
                          {p.capabilities?.canals && (
                            <span className="text-[10px] px-2 py-0.5 rounded-full bg-indigo-950/50 border border-indigo-700/40 text-indigo-200">
                              Průplavy
                            </span>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </section>

        <section className="bg-slate-900 rounded-xl p-6 border border-slate-800 shadow">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
            <h2 className="text-slate-100 font-semibold flex items-center gap-2">{t('settings.modules_title')}</h2>
            {!isAdmin && (
              <span className="text-xs text-slate-400 bg-slate-800 px-2 py-0.5 rounded border border-slate-700">
                Pouze pro administrátora
              </span>
            )}
          </div>
          {loading ? (
            <p className="text-slate-400 text-sm">{t('common.loading')}</p>
          ) : (
            <div className="space-y-3">
              {modules.map((mod) => (
                <div
                  key={mod.id}
                  className="flex items-center justify-between bg-slate-800/70 rounded-lg p-4 border border-slate-700/60 hover:border-slate-600 transition"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-lg">{mod.icon || '📦'}</span>
                      <p className="text-slate-100 font-semibold text-sm">{mod.name}</p>
                      <span className="text-[10px] text-slate-500 font-mono">v{mod.version}</span>
                    </div>
                    <p className="text-slate-400 text-xs mt-1">{mod.description || 'Bez popisu.'}</p>
                  </div>
                  <label className="relative inline-flex items-center cursor-pointer">
                    <input
                      type="checkbox"
                      checked={mod.is_active}
                      onChange={() => handleToggleModule(mod)}
                      disabled={!isAdmin || mod.slug === 'logbook' || mod.slug === 'gps'}
                      className="sr-only peer"
                    />
                    <div className="w-11 h-6 bg-slate-600 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-blue-600 peer-disabled:opacity-50"></div>
                  </label>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="bg-slate-900 rounded-xl p-6 border border-slate-800 shadow space-y-4">
          <h2 className="text-slate-100 font-semibold mb-2 flex items-center gap-2">{t('settings.account_title')}</h2>
          <div className="flex flex-col sm:flex-row gap-3">
            <button
              type="button"
              onClick={handleLogout}
              className="flex-1 px-4 py-3 bg-slate-800 hover:bg-slate-700 text-slate-100 border border-slate-700 rounded-lg font-semibold text-sm transition"
            >
              {t('common.logout')}
            </button>
            <button
              type="button"
              onClick={handleDeleteAccount}
              className="flex-1 px-4 py-3 bg-red-900/40 hover:bg-red-800/60 text-red-200 border border-red-700/50 rounded-lg font-semibold text-sm transition"
            >
              {t('common.delete_account')}
            </button>
          </div>
        </section>

        <button
          type="button"
          onClick={handleSavePreferences}
          className="w-full px-4 py-3 bg-blue-600 hover:bg-blue-700 text-white rounded-lg font-semibold text-sm transition shadow-lg shadow-blue-500/15"
        >
          {t('common.save')}
        </button>
      </main>
    </div>
  );
}
