import type { Metadata, Viewport } from 'next';
import './globals.css';
import { appPath } from '@/lib/paths';
import PwaRegistrar from '@/components/PwaRegistrar';

export const metadata: Metadata = {
  title: 'Logbook — Smart Maritime Logbook',
  description: 'AI-driven modular logbook for sailors and yachtsmen',
  manifest: appPath('/manifest.json'),
  appleWebApp: {
    capable: true,
    statusBarStyle: 'black-translucent',
    title: 'Logbook',
  },
};

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  themeColor: '#0f172a',
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="cs">
      <body className="bg-slate-900 text-slate-100 antialiased">
        <PwaRegistrar />
        {children}
      </body>
    </html>
  );
}
