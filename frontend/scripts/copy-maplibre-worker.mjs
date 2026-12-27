import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendRoot = path.resolve(__dirname, '..');

const pkgPath = path.join(frontendRoot, 'node_modules', 'maplibre-gl', 'package.json');
if (!fs.existsSync(pkgPath)) {
  throw new Error(`Missing maplibre-gl package.json at ${pkgPath}`);
}

const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8'));
const version = pkg?.version;
if (typeof version !== 'string' || !version.trim()) {
  throw new Error(`Missing or invalid version in ${pkgPath}`);
}

const distDir = path.join(frontendRoot, 'node_modules', 'maplibre-gl', 'dist');
const filesToCopy = ['maplibre-gl-worker.mjs', 'maplibre-gl-shared.mjs'];

for (const file of filesToCopy) {
  const src = path.join(distDir, file);
  if (!fs.existsSync(src)) {
    throw new Error(`Missing MapLibre worker file: ${src}`);
  }
}

const vendorBaseDir = path.join(frontendRoot, 'public', 'vendor', 'maplibre');
const targetDir = path.join(vendorBaseDir, version);

fs.rmSync(vendorBaseDir, { recursive: true, force: true });
fs.mkdirSync(targetDir, { recursive: true });

for (const file of filesToCopy) {
  fs.copyFileSync(path.join(distDir, file), path.join(targetDir, file));
}

console.log(
  `[copy-maplibre-worker] Copied ${filesToCopy.join(', ')} to public/vendor/maplibre/${version}/`,
);
