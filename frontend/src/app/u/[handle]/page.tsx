import type { Metadata } from 'next';
import PublicProfileView from '@/components/PublicProfileView';

export const dynamic = 'force-dynamic';

const API_ORIGIN = process.env.LOGBOOK_API_ORIGIN || 'http://127.0.0.1:8000';

export async function generateMetadata({
  params,
}: {
  params: Promise<{ handle: string }>;
}): Promise<Metadata> {
  const { handle: rawHandle } = await params;
  const handle = decodeURIComponent(rawHandle).replace(/^@+/, '');

  try {
    const res = await fetch(`${API_ORIGIN}/api/v1/portal/u/${encodeURIComponent(handle)}`, {
      cache: 'no-store',
    });
    if (res.ok) {
      const data = await res.json();
      const displayName = data.display_name || `@${handle}`;
      const title = `${displayName} (@${handle}) | Logbook`;
      const seaNm = Number(data?.stats?.total_sea_nm || 0).toFixed(1);
      const ashoreKm = Number(data?.stats?.total_ashore_km || 0).toFixed(1);
      const voyagesCount = Number(data?.stats?.voyages_count || 0);
      const description =
        data.bio?.trim() ||
        `Veřejný profil tvůrce ${displayName}: ${voyagesCount} cest, ${seaNm} NM na moři, ${ashoreKm} km po souši.`;
      return {
        title,
        description,
        openGraph: {
          title,
          description,
          type: 'profile',
          url: `https://denik.namornici.online/@${handle}`,
        },
      };
    }
  } catch {
    // Fallback metadata when backend is temporarily unreachable during SSR
  }

  return {
    title: `@${handle} | Logbook`,
    description: `Veřejný cestovatelský a námořní profil @${handle}.`,
  };
}

export default async function PublicProfilePage({
  params,
}: {
  params: Promise<{ handle: string }>;
}) {
  const { handle: rawHandle } = await params;
  const handle = decodeURIComponent(rawHandle).replace(/^@+/, '');
  return <PublicProfileView handle={handle} />;
}
