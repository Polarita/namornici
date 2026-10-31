import { defineMiddleware } from 'astro:middleware';

export const onRequest = defineMiddleware(async (context, next) => {
  const siteBase = (
    process.env.PUBLIC_SITE_URL ||
    import.meta.env.PUBLIC_SITE_URL ||
    'https://namornici.online'
  ).replace(/\/$/, '');

  if (context.url.pathname === '/dovolena/' || context.url.pathname === '/dovolena') {
    return new Response(null, {
      status: 301,
      headers: { Location: `${siteBase}/`, 'Referrer-Policy': 'no-referrer' },
    });
  }

  const response = await next();
  const headers = new Headers(response.headers);
  headers.set('X-Content-Type-Options', 'nosniff');
  headers.set('Referrer-Policy', 'strict-origin-when-cross-origin');
  headers.set('X-Frame-Options', 'SAMEORIGIN');

  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
});
