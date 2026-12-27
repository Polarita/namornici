import type { Metadata } from 'next';
import PublicVoyageClient from '@/components/PublicVoyageClient';

export const dynamic = 'force-dynamic';

const API_ORIGIN = process.env.LOGBOOK_API_ORIGIN || 'http://127.0.0.1:8000';

export async function generateMetadata({
  params,
}: {
  params: Promise<{ handle: string; slug: string }>;
}): Promise<Metadata> {
  const { handle: rawHandle, slug: rawSlug } = await params;
  const handle = decodeURIComponent(rawHandle).replace(/^@+/, '');
  const slug = decodeURIComponent(rawSlug);
  const canonicalUrl = `https://denik.namornici.online/@${handle}/${slug}`;

  try {
    const res = await fetch(
      `${API_ORIGIN}/api/v1/portal/u/${encodeURIComponent(handle)}/${encodeURIComponent(slug)}`,
      { cache: 'no-store' },
    );
    if (res.ok) {
      const data = await res.json();
      const lb = data.logbook || {};
      const owner = data.owner || {};
      const stats = data.stats || {};
      const title = `${lb.title || slug} · ${owner.display_name || `@${handle}`} | Logbook`;
      const routeText =
        lb.voyage_from || lb.voyage_to
          ? `Trasa: ${lb.voyage_from || '—'} → ${lb.voyage_to || '—'}. `
          : '';
      const seaNm = Number(stats.sea_distance_nm || 0).toFixed(1);
      const ashoreKm = Number(stats.ashore_distance_km || 0).toFixed(1);
      const description = `${routeText}${lb.vessel_name ? `Loď: ${lb.vessel_name}. ` : ''}${seaNm} NM na moři, ${ashoreKm} km po souši, ${stats.entries_count || 0} zápisů.`;

      return {
        title,
        description,
        openGraph: {
          title,
          description,
          type: 'article',
          url: canonicalUrl,
        },
      };
    }
  } catch {
    // Fallback metadata when backend is temporarily unreachable during SSR
  }

  return {
    title: `${slug} · @${handle} | Logbook`,
    description: `Veřejný lodní deník a mapa cesty od @${handle}.`,
    openGraph: {
      title: `${slug} · @${handle} | Logbook`,
      description: `Veřejný lodní deník a mapa cesty od @${handle}.`,
      type: 'article',
      url: canonicalUrl,
    },
  };
}

export default async function PublicVoyagePage({
  params,
}: {
  params: Promise<{ handle: string; slug: string }>;
}) {
  const { handle: rawHandle, slug: rawSlug } = await params;
  const handle = decodeURIComponent(rawHandle).replace(/^@+/, '');
  const slug = decodeURIComponent(rawSlug);
  return <PublicVoyageClient handle={handle} slug={slug} />;
}
