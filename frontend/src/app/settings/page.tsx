'use client';
import { appPath } from '@/lib/paths';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { modulesApi, authApi } from '@/lib/api';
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
  const [loading, setLoading] = useState(true);
  const [isAdmin, setIsAdmin] = useState(false);
  const [theme, setTheme] = useState<'dark' | 'light'>('dark');
  const [notifications, setNotifications] = useState(true);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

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

  const fetchSettingsData = async () => {
    if (!mounted || !token) return;
    setLoading(true);
    try {
      const [me, modList] = await Promise.all([
        authApi.getMe(token).catch(() => null),
        modulesApi.list(token),
      ]);
      setIsAdmin(me?.role === 'admin');
      setModules(modList as Module[]);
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
