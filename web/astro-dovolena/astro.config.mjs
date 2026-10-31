import { defineConfig } from 'astro/config';
import node from '@astrojs/node';

export default defineConfig({
  site: process.env.PUBLIC_SITE_URL || 'https://namornici.online',
  compressHTML: true, // Preserve inline whitespace across the Astro 7 compiler upgrade.
  trailingSlash: 'ignore',
  output: 'server',
  adapter: node({
    mode: 'standalone',
  }),
  server: {
    host: process.env.HOST || '0.0.0.0',
    port: Number(process.env.PORT || 3030),
  },
});
