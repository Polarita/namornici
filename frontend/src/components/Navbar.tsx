'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { authApi } from '@/lib/api';
import { useTranslation } from '@/lib/i18n';
import { clearOfflineCache } from '@/lib/offline-idb';

export default function Navbar() {
  const pathname = usePathname();
  const router = useRouter();
  const { lang, changeLanguage } = useTranslation();
  const [token, setToken] = useState<string | null>(null);
  const [userHandle, setUserHandle] = useState<string | null>(null);

  useEffect(() => {
    const storedToken = localStorage.getItem('token');
    setToken(storedToken);
    if (storedToken) {
      authApi
        .getMe(storedToken)
        .then((me) => {
          const clean = me?.handle ? String(me.handle).replace(/^@+/, '').trim() : '';
          setUserHandle(clean || null);
        })
        .catch(() => {
          setUserHandle(null);
        });
    } else {
      setUserHandle(null);
    }
  }, [pathname]);

  const handleLogout = () => {
    localStorage.removeItem('token');
    localStorage.removeItem('refresh_token');
    localStorage.removeItem('selectedVesselId');
    localStorage.removeItem('selectedLogbookId');
    void clearOfflineCache();
    setToken(null);
    setUserHandle(null);
    router.push('/login');
  };

  const navItems = [
    { label: 'Deníky', href: '/logbook', icon: '📖' },
    { label: 'Lodě', href: '/vessels', icon: '⛵' },
    { label: 'Posádka & Služby', href: '/crew', icon: '👥' },
    { label: 'Meteo & Synoptika', href: '/weather', icon: '🌤️' },
    { label: 'Kotvení & Alarm', href: '/anchoring', icon: '⚓' },
    { label: 'Lodní Pokladna', href: '/cashbox', icon: '💰' },
    { label: 'Plánovač tras', href: '/routes', icon: '🧭' },
    { label: 'Mapa & AIS', href: '/map', icon: '🗺️' },
    { label: 'AI Studio', href: '/studio', icon: '📣' },
  ];

  return (
    <header className="border-b border-slate-800 bg-slate-900/90 backdrop-blur sticky top-0 z-50">
      <div className="mx-auto flex max-w-7xl flex-wrap gap-3 items-center justify-between px-4 py-3 sm:px-6">
        <div className="flex items-center space-x-6">
          <Link href="/" className="flex items-center space-x-2">
            <span className="text-2xl">⚓</span>
            <span className="text-xl font-bold bg-gradient-to-r from-blue-400 to-cyan-300 bg-clip-text text-transparent">
              Logbook
            </span>
          </Link>

          {token && (
            <nav aria-label="Hlavní navigace" className="hidden lg:flex items-center space-x-1">
              {navItems.map((item) => {
                const active = pathname === item.href || pathname.startsWith(item.href + '/');
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={`flex items-center space-x-1.5 px-2.5 py-1.5 rounded-lg text-sm font-medium transition-all whitespace-nowrap ${
                      active
                        ? 'bg-blue-600/30 text-blue-400 border border-blue-500/30 shadow-sm'
                        : 'text-slate-300 hover:text-white hover:bg-slate-800/60'
                    }`}
                  >
                    <span>{item.icon}</span>
                    <span>{item.label}</span>
                  </Link>
                );
              })}
            </nav>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Language Selector */}
          <div className="flex items-center bg-slate-800 rounded-lg p-0.5 border border-slate-700">
            <button
              onClick={() => changeLanguage('cs')}
              className={`px-2 py-0.5 text-xs font-semibold rounded ${
                lang === 'cs' ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              CS
            </button>
            <button
              onClick={() => changeLanguage('en')}
              className={`px-2 py-0.5 text-xs font-semibold rounded ${
                lang === 'en' ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              EN
            </button>
          </div>

          <Link
            href="/help"
            className="text-slate-300 hover:text-white text-sm font-medium flex items-center space-x-1 px-2 py-1 rounded hover:bg-slate-800"
            title="Nápověda"
          >
            <span>❓</span>
            <span className="hidden sm:inline">Nápověda</span>
          </Link>

          {token ? (
            <div className="flex items-center space-x-2">
              {userHandle && (
                <Link
                  href={`/@${userHandle}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-full bg-cyan-950/60 border border-cyan-700/50 px-2.5 py-1 text-xs font-medium text-cyan-300 hover:bg-cyan-900/70 hover:text-cyan-100 transition whitespace-nowrap"
                  title="Veřejný profil"
                >
                  <span>⚓</span>
                  <span>@{userHandle}</span>
                </Link>
              )}
              <Link
                href="/settings"
                className="text-slate-300 hover:text-white text-sm font-medium px-2 py-1 rounded hover:bg-slate-800"
                title="Nastavení"
              >
                ⚙️
              </Link>
              <button
                onClick={handleLogout}
                className="rounded-lg bg-red-950/60 border border-red-800/50 px-3 py-1 text-xs font-medium text-red-300 hover:bg-red-900/80 transition-all"
              >
                Odhlásit
              </button>
            </div>
          ) : (
            <div className="flex items-center space-x-2">
              <Link
                href="/login"
                className="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-500 shadow-sm"
              >
                Přihlásit
              </Link>
            </div>
          )}
        </div>
      </div>

      {/* Mobile Nav Bar */}
      {token && (
        <nav aria-label="Mobilní navigace" className="lg:hidden flex flex-wrap gap-2 border-t border-slate-800 px-4 py-2">
          {navItems.map((item) => {
            const active = pathname === item.href || pathname.startsWith(item.href + '/');
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`flex items-center space-x-1 min-h-11 px-2.5 py-2 rounded-md text-xs font-medium whitespace-nowrap ${
                  active
                    ? 'bg-blue-600/30 text-blue-400 border border-blue-500/30'
                    : 'text-slate-400 hover:text-white hover:bg-slate-800'
                }`}
              >
                <span>{item.icon}</span>
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
      )}
    </header>
  );
}
