// Whale key profiles (multi-key patch for api-balance-whale).
// Adds a multi-profile layer on top of the original two-state provider route:
// each relay profile owns one DPAPI-encrypted token file; switching a profile
// swaps the live token file (with backup) and then reuses the original
// provider-route apply-toggle chain to land on the right route mode.
// Plaintext keys never touch disk or logs: they arrive via the dispatcher,
// are piped to scripts/profile-token-set.ps1 over stdin, and are stored only
// as DPAPI ciphertext (CurrentUser scope), same as provider-token.ps1 reads.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn, spawnSync } from 'node:child_process';
import { providerRouteStatus, scheduleProviderToggle } from './provider-route.mjs';

const CODEX_HOME = process.env.CODEX_HOME || path.join(os.homedir(), '.codex');
const DATA_DIR = path.join(CODEX_HOME, 'whale-widget');
const ROUTE_FILE = path.join(DATA_DIR, 'provider-route.json');
const ROUTE_LOCK = path.join(DATA_DIR, 'provider-route.lock');
const PROFILES_DIR = path.join(DATA_DIR, 'provider-profiles');
const PROFILES_FILE = path.join(PROFILES_DIR, 'profiles.json');
const SELF_LOCK = path.join(PROFILES_DIR, 'switch.lock');
const MODULE_FILE = fileURLToPath(import.meta.url);
const SETTER_FILE = path.join(path.dirname(MODULE_FILE), '..', 'scripts', 'profile-token-set.ps1');

const readJson = (file, fallback = {}) => { try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return fallback; } };
const writeJson = (file, value) => {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const temporary = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(temporary, JSON.stringify(value, null, 2), { mode: 0o600 });
  fs.renameSync(temporary, file);
};

const DEFAULT_PROFILES = [
  { id: 'subscription', name: '会员订阅', kind: 'subscription' },
  { id: 'project-a', name: '项目A', kind: 'relay', tokenFile: 'project-a.dpapi' },
  { id: 'project-b', name: '项目B', kind: 'relay', tokenFile: 'project-b.dpapi' },
  { id: 'project-c', name: '项目C', kind: 'relay', tokenFile: 'project-c.dpapi' },
];
const validId = id => typeof id === 'string' && /^[a-z0-9-]{1,40}$/.test(id);
const tokenPath = profile => path.join(PROFILES_DIR, profile.tokenFile || '');
const hasKey = profile => profile.kind === 'relay' && !!profile.tokenFile && fs.existsSync(tokenPath(profile));

function ensureStore() {
  fs.mkdirSync(PROFILES_DIR, { recursive: true });
  const store = readJson(PROFILES_FILE, null);
  if (store && Array.isArray(store.profiles) && store.profiles.length) return store;
  const mode = providerRouteStatus().mode;
  const seeded = {
    version: 1,
    activeProfileId: mode === 'subscription' ? 'subscription' : null,
    profiles: DEFAULT_PROFILES.map(p => ({ ...p })),
    lastSwitch: null,
  };
  writeJson(PROFILES_FILE, seeded);
  return seeded;
}

function lockAlive(lockFile) {
  let stat;
  try { stat = fs.statSync(lockFile); } catch (error) { if (error.code === 'ENOENT') return false; throw error; }
  let owner;
  try { owner = JSON.parse(fs.readFileSync(lockFile, 'utf8')); } catch {}
  const pid = Number(owner?.pid);
  if (Number.isSafeInteger(pid) && pid > 0) {
    try { process.kill(pid, 0); return true; }
    catch (error) { if (error.code !== 'ESRCH') return true; }
  } else if (Date.now() - stat.mtimeMs < 30_000) return true;
  fs.rmSync(lockFile, { force: true });
  return false;
}
const selfSwitching = () => lockAlive(SELF_LOCK);

function effectiveActiveId(store) {
  const mode = providerRouteStatus().mode;
  if (mode === 'subscription') return 'subscription';
  const current = store.profiles.find(p => p.id === store.activeProfileId);
  return current && current.kind === 'relay' ? current.id : null;
}

export function profilesStatus() {
  const store = ensureStore();
  const route = providerRouteStatus();
  const activeId = effectiveActiveId(store);
  return {
    ok: true,
    mode: route.mode,
    switching: route.switching || selfSwitching(),
    activeProfileId: activeId,
    profiles: store.profiles.map(p => ({
      id: p.id, name: p.name, kind: p.kind,
      hasKey: p.kind === 'relay' ? hasKey(p) : true,
      active: p.id === activeId,
    })),
    lastSwitch: store.lastSwitch || null,
  };
}

function findProfile(store, id) {
  if (!validId(id)) throw new Error('档案不存在');
  const profile = store.profiles.find(p => p.id === id);
  if (!profile) throw new Error('档案不存在');
  return profile;
}

export function scheduleProfileSwitch(id) {
  const store = ensureStore();
  const profile = findProfile(store, id);
  const route = providerRouteStatus();
  if (route.switching || selfSwitching()) throw new Error('正在切换，请稍候');
  if (profile.id === effectiveActiveId(store)) return { ok: true, already: true, to: profile.id };
  if (profile.kind === 'relay') {
    if (!hasKey(profile)) throw new Error('先给该档案填钥匙');
    const settings = readJson(ROUTE_FILE);
    if (!settings.relayBaseUrl || !settings.relayModel) throw new Error('中转站配置尚未准备好');
  }
  const child = spawn(process.env.WHALE_NODE_PATH || process.execPath, [MODULE_FILE, '--apply-profile', profile.id], { detached: true, windowsHide: true, stdio: 'ignore', env: { ...process.env, CODEX_HOME } });
  child.unref();
  return { ok: true, from: effectiveActiveId(store), to: profile.id, restarting: true };
}

export function setProfileKey(id, key) {
  const store = ensureStore();
  const profile = findProfile(store, id);
  if (profile.kind !== 'relay') throw new Error('订阅档不需要钥匙');
  if (typeof key !== 'string') throw new Error('钥匙保存失败，请重试');
  const value = key.trim();
  if (!value || value.length > 8192 || /[\r\n]/.test(value)) throw new Error('钥匙保存失败，请重试');
  const target = tokenPath(profile);
  const result = spawnSync('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', SETTER_FILE, '-Target', target], { input: value, windowsHide: true, timeout: 20000, maxBuffer: 1024 * 1024 });
  if (result.status !== 0 || !fs.existsSync(target) || fs.statSync(target).size === 0) throw new Error('钥匙保存失败，请重试');
  let liveUpdated = false;
  // Re-keying the profile that is live right now also refreshes the live
  // token file (backed up first), so the new key is the one Codex reads.
  if (effectiveActiveId(store) === profile.id && providerRouteStatus().mode === 'relay') {
    swapLiveToken(profile, store);
    liveUpdated = true;
  }
  return { ok: true, id: profile.id, hasKey: true, liveUpdated };
}

export function clearProfileKey(id) {
  const store = ensureStore();
  const profile = findProfile(store, id);
  if (profile.kind !== 'relay') throw new Error('订阅档没有钥匙');
  try { fs.rmSync(tokenPath(profile), { force: true }); } catch { throw new Error('钥匙清除失败，请重试'); }
  return { ok: true, id: profile.id, hasKey: false };
}

function swapLiveToken(profile, store) {
  const settings = readJson(ROUTE_FILE);
  const livePath = settings.encryptedTokenFile;
  if (!livePath) throw new Error('中转站配置尚未准备好');
  const source = tokenPath(profile);
  if (!fs.existsSync(source)) throw new Error('先给该档案填钥匙');
  if (fs.existsSync(livePath)) {
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const backupRoot = path.join(PROFILES_DIR, 'backups', stamp);
    fs.mkdirSync(backupRoot, { recursive: true });
    fs.copyFileSync(livePath, path.join(backupRoot, 'provider-token.dpapi'));
    writeJson(path.join(backupRoot, 'meta.json'), { at: new Date().toISOString(), previousActiveProfileId: store.activeProfileId || null, replacedBy: profile.id });
  }
  const temporary = `${livePath}.${process.pid}.tmp`;
  fs.copyFileSync(source, temporary);
  fs.renameSync(temporary, livePath);
}

function stopCodex() {
  const script = "$p=Get-Process ChatGPT -ErrorAction SilentlyContinue|Where-Object {$_.MainWindowHandle -ne 0}|Select-Object -First 1;if($p){$p.CloseMainWindow()|Out-Null;Wait-Process -Id $p.Id -Timeout 15 -ErrorAction SilentlyContinue};Get-Process ChatGPT -ErrorAction SilentlyContinue|Stop-Process -Force -ErrorAction SilentlyContinue";
  spawnSync('powershell.exe', ['-NoProfile', '-Command', script], { windowsHide: true, timeout: 25000 });
}
function startCodex() { spawn('explorer.exe', ['shell:AppsFolder\\OpenAI.Codex_2p2nqsd0c76g0!App'], { detached: true, windowsHide: true, stdio: 'ignore' }).unref(); }

function acquireLock(lockFile) {
  for (let attempt = 0; attempt < 2; attempt++) {
    let descriptor;
    try {
      descriptor = fs.openSync(lockFile, 'wx', 0o600);
      fs.writeFileSync(descriptor, JSON.stringify({ pid: process.pid, startedAt: new Date().toISOString() }));
      return descriptor;
    } catch (error) {
      if (descriptor !== undefined) {
        try { fs.closeSync(descriptor); } catch {}
        try { fs.rmSync(lockFile, { force: true }); } catch {}
        throw error;
      }
      if (error.code !== 'EEXIST' || lockAlive(lockFile)) return undefined;
    }
  }
}

async function waitForMode(target, timeoutMs = 120000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const status = providerRouteStatus();
    if (status.mode === target && !status.switching) return true;
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  return false;
}

async function applyProfile(id) {
  fs.mkdirSync(PROFILES_DIR, { recursive: true });
  const lock = acquireLock(SELF_LOCK);
  if (lock === undefined) return;
  const store = ensureStore();
  try {
    const profile = findProfile(store, id);
    const route = providerRouteStatus();
    if (profile.kind === 'subscription') {
      if (route.mode !== 'subscription') {
        scheduleProviderToggle();
        if (!await waitForMode('subscription')) throw new Error('toggle timeout');
      }
      store.activeProfileId = 'subscription';
    } else {
      if (effectiveActiveId(store) !== profile.id || route.mode !== 'relay') {
        swapLiveToken(profile, store);
        if (route.mode !== 'relay') {
          scheduleProviderToggle();
          if (!await waitForMode('relay')) throw new Error('toggle timeout');
        } else {
          // Relay -> relay: the live token file already points at the new
          // key; restart Codex under the route lock so it re-reads it.
          const routeLock = acquireLock(ROUTE_LOCK);
          if (routeLock === undefined) throw new Error('route busy');
          try {
            await new Promise(resolve => setTimeout(resolve, 1400));
            stopCodex();
            startCodex();
          } finally {
            try { fs.closeSync(routeLock); } catch {}
            try { fs.rmSync(ROUTE_LOCK, { force: true }); } catch {}
          }
        }
      }
      store.activeProfileId = profile.id;
    }
    store.lastSwitch = { id: profile.id, ok: true, at: new Date().toISOString(), message: '已切换' };
  } catch {
    store.lastSwitch = { id, ok: false, at: new Date().toISOString(), message: '切换失败，请重试' };
  } finally {
    try { writeJson(PROFILES_FILE, store); } catch {}
    try { fs.closeSync(lock); } catch {}
    try { fs.rmSync(SELF_LOCK, { force: true }); } catch {}
  }
}

const applyIndex = process.argv.indexOf('--apply-profile');
if (applyIndex >= 0 && process.argv[applyIndex + 1]) {
  applyProfile(process.argv[applyIndex + 1]).finally(() => process.exit(0));
}

export const providerProfilesInternals = { ensureStore, effectiveActiveId, PROFILES_DIR, PROFILES_FILE };
