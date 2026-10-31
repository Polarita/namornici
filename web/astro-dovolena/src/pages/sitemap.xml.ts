export const prerender = true;
import type { APIRoute } from 'astro';
import { SAILING_PAGES } from '../lib/sailing-data';

export const GET: APIRoute = () => {
  const base = 'https://namornici.online';
  const urls = SAILING_PAGES.map(
    (p) => `  <url>\n    <loc>${base}${p.path}</loc>\n    <lastmod>2026-10-28T18:00:00+00:00</lastmod>\n  </url>`
  ).join('\n');
  const xml = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`;
  return new Response(xml, {
    status: 200,
    headers: {
      'Content-Type': 'application/xml; charset=utf-8',
    },
  });
};
