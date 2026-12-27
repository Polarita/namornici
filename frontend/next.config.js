/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  output: 'standalone',
  basePath: process.env.NEXT_PUBLIC_BASE_PATH || '',
  experimental: { cpus: 1 },
  async headers() {
    return [
      {
        source: '/vendor/maplibre/:path*.mjs',
        headers: [
          { key: 'Content-Type', value: 'text/javascript; charset=utf-8' },
          { key: 'Cache-Control', value: 'public, max-age=31536000, immutable' },
        ],
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: '/@:handle',
        destination: '/u/:handle',
      },
      {
        source: '/@:handle/:slug',
        destination: '/u/:handle/:slug',
      },
      {
        source: '/api/:path*',
        destination: `${process.env.LOGBOOK_API_ORIGIN || 'http://127.0.0.1:8000'}/api/:path*`,
      },
    ];
  },
};
module.exports = nextConfig;
