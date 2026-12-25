'use client';

import { useEffect } from 'react';
import { appPath } from '@/lib/paths';

export default function PwaRegistrar() {
  useEffect(() => {
    if (typeof window === 'undefined' || !('serviceWorker' in navigator)) return;
    navigator.serviceWorker.register(appPath('/sw.js')).catch(() => {
      // Service worker registration is optional (e.g., restricted browsers/HTTP)
    });
  }, []);

  return null;
}
