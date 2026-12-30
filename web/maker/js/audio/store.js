/* Small IndexedDB metadata store and OPFS media-store helpers. */

const DB_NAME = 'toyo-maker-audio';
const DB_VERSION = 1;
const ACTIVE_KEY = 'toyo-maker-active-audio-job';

function requestResult(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error('IndexedDB request failed'));
  });
}

function transactionDone(tx) {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error || new Error('IndexedDB transaction failed'));
    tx.onabort = () => reject(tx.error || new Error('IndexedDB transaction aborted'));
  });
}

export async function openMetadataDb() {
  const request = indexedDB.open(DB_NAME, DB_VERSION);
  request.onupgradeneeded = () => {
    const db = request.result;
    if (!db.objectStoreNames.contains('jobs')) db.createObjectStore('jobs', { keyPath: 'id' });
    if (!db.objectStoreNames.contains('confirmations')) db.createObjectStore('confirmations', { keyPath: 'id' });
  };
  return requestResult(request);
}

export async function saveJob(job) {
  const db = await openMetadataDb();
  const tx = db.transaction('jobs', 'readwrite');
  tx.objectStore('jobs').put(job);
  await transactionDone(tx);
  db.close();
}

export async function getJob(id) {
  const db = await openMetadataDb();
  const tx = db.transaction('jobs', 'readonly');
  const result = await requestResult(tx.objectStore('jobs').get(id));
  db.close();
  return result || null;
}

export async function deleteJob(id) {
  const db = await openMetadataDb();
  const tx = db.transaction('jobs', 'readwrite');
  tx.objectStore('jobs').delete(id);
  await transactionDone(tx);
  db.close();
}

export async function listJobs() {
  const db = await openMetadataDb();
  const tx = db.transaction('jobs', 'readonly');
  const result = await requestResult(tx.objectStore('jobs').getAll());
  db.close();
  return result || [];
}

export function activeAudioJobId() {
  try { return localStorage.getItem(ACTIVE_KEY); } catch { return null; }
}

export function setActiveAudioJobId(id) {
  try {
    if (id) localStorage.setItem(ACTIVE_KEY, id);
    else localStorage.removeItem(ACTIVE_KEY);
  } catch { /* private-mode localStorage can be unavailable */ }
}

async function audioRoot(create) {
  const root = await navigator.storage.getDirectory();
  const maker = await root.getDirectoryHandle('toyo-maker', { create });
  return maker.getDirectoryHandle('audio-tracks', { create });
}

export async function trackDirectory(jobId, create = true) {
  return (await audioRoot(create)).getDirectoryHandle(jobId, { create });
}

export async function getTrackFile(jobId, trackId) {
  const dir = await trackDirectory(jobId, false);
  return (await dir.getFileHandle(`${trackId}.mp3`)).getFile();
}

export async function listTrackFiles(jobId) {
  const found = [];
  try {
    const dir = await trackDirectory(jobId, false);
    for await (const [name, handle] of dir.entries()) {
      if (handle.kind === 'file' && name.endsWith('.mp3')) found.push({ name, handle });
    }
  } catch (error) {
    if (error?.name !== 'NotFoundError') throw error;
  }
  return found;
}

export async function removeTrackFile(jobId, trackId) {
  try {
    const dir = await trackDirectory(jobId, false);
    await dir.removeEntry(`${trackId}.mp3`);
    return true;
  } catch (error) {
    if (error?.name === 'NotFoundError') return false;
    throw error;
  }
}

export async function clearJobMedia(jobId) {
  try {
    const root = await audioRoot(false);
    await root.removeEntry(jobId, { recursive: true });
    return true;
  } catch (error) {
    if (error?.name === 'NotFoundError') return false;
    throw error;
  }
}

export async function clearAllTemporaryAudio() {
  try {
    const root = await audioRoot(false);
    // Remove only our entries; never touch another origin feature's stores.
    let removed = 0;
    for await (const [name, handle] of root.entries()) {
      if (handle.kind === 'directory') {
        await root.removeEntry(name, { recursive: true });
        removed += 1;
      }
    }
    return removed;
  } catch (error) {
    if (error?.name === 'NotFoundError') return 0;
    throw error;
  }
}

export async function temporaryAudioUsage() {
  let bytes = 0;
  let files = 0;
  try {
    const root = await audioRoot(false);
    for await (const [, job] of root.entries()) {
      if (job.kind !== 'directory') continue;
      for await (const [name, handle] of job.entries()) {
        if (handle.kind !== 'file') continue;
        bytes += (await handle.getFile()).size;
        files += 1;
      }
    }
  } catch (error) {
    if (error?.name !== 'NotFoundError') throw error;
  }
  return { bytes, files };
}

export async function storageEstimate() {
  if (!navigator.storage?.estimate) return { quota: null, usage: null };
  try { return await navigator.storage.estimate(); } catch { return { quota: null, usage: null }; }
}

export async function persistAudioStorage() {
  if (!navigator.storage?.persist) return false;
  try { return await navigator.storage.persist(); } catch { return false; }
}

export function downloadBlob(blob, fileName) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = fileName;
  anchor.rel = 'noopener';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
