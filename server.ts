import crypto from 'node:crypto';
import express from 'express';
import fs from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createOsBridge } from './src/server/osBridge.ts';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT || 3000);
const HOST = process.env.HOST || '127.0.0.1';
const RAW_DATA_DIR = (process.env.SYNAPSE_DATA_DIR || '').trim();
const DATA_DIR =
  RAW_DATA_DIR && RAW_DATA_DIR !== '0'
    ? path.resolve(RAW_DATA_DIR)
    : path.join(__dirname, '.synapse-data');
const OS_BRIDGE_TOKEN =
  (process.env.SYNAPSE_OS_BRIDGE_TOKEN || '').trim() || crypto.randomBytes(32).toString('hex');

function injectOsTokenMeta(html: string, token: string): string {
  const safeToken = token.replace(/[^a-zA-Z0-9_-]/g, '');
  if (html.includes('name="synapse-os-token"')) return html;
  return html.replace('</head>', `  <meta name="synapse-os-token" content="${safeToken}" />\n  </head>`);
}

async function main() {
  const app = express();
  const allowNonLoopback = !['127.0.0.1', '::1', 'localhost'].includes(HOST.toLowerCase());
  const bridge = createOsBridge({
    workspaceDir: __dirname,
    dataDir: DATA_DIR,
    authToken: OS_BRIDGE_TOKEN,
    allowNonLoopback,
  });

  app.use('/api/os', bridge.router);
  app.use('/api/os', (_req, res) => {
    res.status(404).json({ error: 'Unbekannter OS-Bridge-Endpunkt.' });
  });

  if (process.env.NODE_ENV !== 'production') {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      plugins: [
        {
          name: 'synapse-os-token-inject',
          transformIndexHtml(html: string) {
            return injectOsTokenMeta(html, OS_BRIDGE_TOKEN);
          },
        },
      ],
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.join(__dirname, 'dist');
    const indexHtmlRaw = await fs.readFile(path.join(distDir, 'index.html'), 'utf8');
    const indexHtmlWithToken = injectOsTokenMeta(indexHtmlRaw, OS_BRIDGE_TOKEN);
    app.use(express.static(distDir, { index: false }));
    app.get('*', (_req, res) => {
      res.type('html').send(indexHtmlWithToken);
    });
  }

  const server = http.createServer(app);
  server.listen(PORT, HOST, () => {
    console.log(`SYNAPSE-CLS Observatory server listening on http://${HOST}:${PORT}`);
  });

  const gracefulShutdown = async () => {
    await bridge.shutdownAll();
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 2000);
  };

  process.on('SIGINT', () => {
    void gracefulShutdown();
  });
  process.on('SIGTERM', () => {
    void gracefulShutdown();
  });
}

main().catch((err) => {
  console.error('Failed to start SYNAPSE-CLS Observatory server:', err);
  process.exit(1);
});
