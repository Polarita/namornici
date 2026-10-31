FROM node:22-bookworm-slim@sha256:4b150b48b4116e2a22f2c39cc27025fbf4f153e2078fd3b14d159fdb5c7279da AS build
WORKDIR /app
COPY web/astro-dovolena/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/astro-dovolena/ ./
RUN npm run build && npm prune --omit=dev --no-audit --no-fund
FROM node:22-bookworm-slim@sha256:4b150b48b4116e2a22f2c39cc27025fbf4f153e2078fd3b14d159fdb5c7279da
WORKDIR /app
ENV NODE_ENV=production HOST=0.0.0.0 PORT=3030
COPY --from=build --chown=1000:1000 /app/dist ./dist
COPY --from=build --chown=1000:1000 /app/node_modules ./node_modules
COPY --from=build --chown=1000:1000 /app/package.json ./package.json
USER 1000:1000
EXPOSE 3030
CMD ["node", "dist/server/entry.mjs"]
