const { app, BrowserWindow, globalShortcut, shell } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');

const ROOT_DIR = path.resolve(__dirname, '..');
const PORT = Number(process.env.SYNAPSE_PORT || 3456);
let serverProc = null;

function resolveServerCommand() {
  const compiledServer = path.join(ROOT_DIR, 'server.js');
  if (fs.existsSync(compiledServer)) {
    return { command: process.execPath, args: [compiledServer], useRunAsNode: true };
  }
  const tsxCli = path.join(ROOT_DIR, 'node_modules', 'tsx', 'dist', 'cli.mjs');
  const serverTs = path.join(ROOT_DIR, 'server.ts');
  if (fs.existsSync(tsxCli)) {
    return { command: process.execPath, args: [tsxCli, serverTs], useRunAsNode: true };
  }
  const localTsxBin = path.join(
    ROOT_DIR,
    'node_modules',
    '.bin',
    process.platform === 'win32' ? 'tsx.cmd' : 'tsx'
  );
  if (fs.existsSync(localTsxBin)) {
    return { command: localTsxBin, args: [serverTs], useRunAsNode: false };
  }
  return { command: 'node', args: [serverTs], useRunAsNode: false };
}

function waitForServer(url, retries = 40) {
  return new Promise((resolve, reject) => {
    const attempt = (left) => {
      http
        .get(url, (res) => {
          res.resume();
          resolve();
        })
        .on('error', () => {
          if (left <= 0) {
            reject(new Error('SYNAPSE-CLS Server hat nicht rechtzeitig geantwortet.'));
          } else {
            setTimeout(() => attempt(left - 1), 250);
          }
        });
    };
    attempt(retries);
  });
}

function createDesktopWindow(query = '') {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 920,
    minHeight: 640,
    backgroundColor: '#0B0F17',
    title: 'SYNAPSE-CLS Observatory',
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  const targetUrl = `http://127.0.0.1:${PORT}${query ? `?${query}` : ''}`;
  win.loadURL(targetUrl);

  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(`http://127.0.0.1:${PORT}`)) {
      const parsed = new URL(url);
      createDesktopWindow(parsed.searchParams.toString());
      return { action: 'deny' };
    }
    shell.openExternal(url);
    return { action: 'deny' };
  });

  return win;
}

app.whenReady().then(async () => {
  const launch = resolveServerCommand();
  const env = {
    ...process.env,
    NODE_ENV: 'production',
    PORT: String(PORT),
    HOST: '127.0.0.1',
    ...(launch.useRunAsNode ? { ELECTRON_RUN_AS_NODE: '1' } : {}),
  };
  serverProc = spawn(launch.command, launch.args, {
    cwd: ROOT_DIR,
    env,
    stdio: 'inherit',
    windowsHide: true,
    shell: false,
  });

  await waitForServer(`http://127.0.0.1:${PORT}/api/os/health`);
  createDesktopWindow();

  globalShortcut.register('CommandOrControl+Shift+N', () => {
    createDesktopWindow('adapter=hermes&window=sessions&detached=1');
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('will-quit', () => {
  globalShortcut.unregisterAll();
  if (serverProc && serverProc.pid) {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/PID', String(serverProc.pid), '/T', '/F'], {
        stdio: 'ignore',
        windowsHide: true,
      });
    } else {
      serverProc.kill('SIGTERM');
    }
    serverProc = null;
  }
});
