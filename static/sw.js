/**
 * sw.js — SQA AI-Driven PWA Service Worker
 *
 * Funcionalidades:
 * 1. Cache de recursos estáticos (app shell) para carga instantánea
 * 2. Detección de conectividad en tiempo real
 * 3. Cola offline de PDFs pendientes (IndexedDB)
 * 4. Sync automático cuando vuelve la señal (Background Sync API)
 * 5. Notificación push cuando se sincroniza exitosamente
 */

const CACHE_NAME    = 'sqa-ai-driven-v3';
const SYNC_TAG      = 'sqa-sync-pdfs';
const DB_NAME       = 'sqa-offline-db';
const DB_VERSION    = 1;
const STORE_PENDING = 'pending_uploads';

// Recursos del app shell que se cachean para uso offline
const APP_SHELL = [
  '/',
  '/trabajador',
  '/static/css/app.css',
  'https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@500;700&display=swap',
];

// ── Instalación ───────────────────────────────────────────────────────────────
self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => {
      // Cache app shell (ignora errores en recursos opcionales)
      return Promise.allSettled(
        APP_SHELL.map(url => cache.add(url).catch(() => null))
      );
    }).then(() => self.skipWaiting())
  );
});

// ── Activación ────────────────────────────────────────────────────────────────
self.addEventListener('activate', event => {
  event.waitUntil(
    Promise.all([
      // Limpiar caches viejos
      caches.keys().then(keys =>
        Promise.all(
          keys.filter(k => k !== CACHE_NAME)
              .map(k => caches.delete(k))
        )
      ),
      self.clients.claim(),
    ])
  );
});

// ── Fetch: Network First con fallback a cache ────────────────────────────────
self.addEventListener('fetch', event => {
  const { request } = event;
  const url = new URL(request.url);

  // No interceptar: APIs de terceros, Chrome extensions, etc.
  if (!url.origin.includes(self.location.origin) &&
      !url.hostname.includes('fonts.googleapis.com') &&
      !url.hostname.includes('fonts.gstatic.com')) {
    return;
  }

  // Para uploads de PDF → interceptar y encolar si no hay conexión
  if (url.pathname === '/api/alertas/subir' && request.method === 'POST') {
    event.respondWith(handleUpload(request));
    return;
  }

  // Para navegación → Network first, fallback a cache
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then(response => {
          const clone = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(request, clone));
          return response;
        })
        .catch(() => caches.match(request).then(r => r || caches.match('/')))
    );
    return;
  }

  // Para estáticos → Cache first
  if (url.pathname.startsWith('/static/') ||
      url.hostname.includes('fonts.gstatic.com') ||
      url.hostname.includes('cdnjs.cloudflare.com')) {
    event.respondWith(
      caches.match(request).then(cached => {
        if (cached) return cached;
        return fetch(request).then(response => {
          const clone = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(request, clone));
          return response;
        });
      })
    );
    return;
  }

  // Para APIs → Network first sin cache
  event.respondWith(fetch(request).catch(() => {
    return new Response(
      JSON.stringify({
        error: 'Sin conexión',
        offline: true,
        mensaje: 'No hay conexión a internet. Tu información se sincronizará automáticamente cuando se restablezca la señal.'
      }),
      { status: 503, headers: { 'Content-Type': 'application/json' } }
    );
  }));
});

// ── Manejo de uploads de PDF offline ─────────────────────────────────────────
async function handleUpload(request) {
  try {
    // Intentar envío normal
    const response = await fetch(request.clone());
    return response;
  } catch (error) {
    // Sin conexión → guardar en IndexedDB para sync posterior
    try {
      const formData  = await request.formData();
      const timestamp = Date.now();

      // Convertir FormData a objeto serializable
      const uploadData = {
        id:        `upload_${timestamp}`,
        timestamp,
        url:       request.url,
        oc:        formData.get('oc') || '',
        proveedor: formData.get('proveedor') || '',
        desviacion:formData.get('desviacion') || '',
        pdfs:      [],
      };

      // Leer bytes de cada PDF
      const pdfFiles = formData.getAll('pdfs');
      for (const file of pdfFiles) {
        const buffer = await file.arrayBuffer();
        uploadData.pdfs.push({
          nombre:   file.name,
          tipo:     file.type,
          tamaño:   file.size,
          datos:    Array.from(new Uint8Array(buffer)), // serializable
        });
      }

      // Guardar en IndexedDB
      await guardarPendiente(uploadData);

      // Registrar Background Sync
      await self.registration.sync.register(SYNC_TAG);

      // Notificar al cliente que quedó encolado
      const clients = await self.clients.matchAll();
      clients.forEach(client => client.postMessage({
        tipo:    'UPLOAD_ENCOLADO',
        id:      uploadData.id,
        archivo: uploadData.pdfs.map(p => p.nombre).join(', '),
        mensaje: `📦 Sin señal — "${uploadData.pdfs.map(p=>p.nombre).join(', ')}" guardado localmente. Se enviará automáticamente cuando vuelva la conexión.`,
      }));

      return new Response(
        JSON.stringify({
          success:  true,
          offline:  true,
          encolado: true,
          mensaje:  `PDF guardado localmente. Se enviará cuando vuelva la conexión.`,
          id:       uploadData.id,
        }),
        { status: 202, headers: { 'Content-Type': 'application/json' } }
      );
    } catch (dbError) {
      return new Response(
        JSON.stringify({
          success: false,
          error:   'Sin conexión y no se pudo guardar localmente.',
        }),
        { status: 503, headers: { 'Content-Type': 'application/json' } }
      );
    }
  }
}

// ── Background Sync ───────────────────────────────────────────────────────────
self.addEventListener('sync', event => {
  if (event.tag === SYNC_TAG) {
    event.waitUntil(sincronizarPendientes());
  }
});

async function sincronizarPendientes() {
  const pendientes = await obtenerPendientes();
  if (!pendientes.length) return;

  const clientes = await self.clients.matchAll();

  for (const item of pendientes) {
    try {
      // Reconstruir FormData desde los datos guardados
      const fd = new FormData();
      fd.append('oc',         item.oc || '');
      fd.append('proveedor',  item.proveedor || '');
      fd.append('desviacion', item.desviacion || '');

      for (const pdf of item.pdfs) {
        const bytes = new Uint8Array(pdf.datos);
        const blob  = new Blob([bytes], { type: pdf.tipo });
        fd.append('pdfs', blob, pdf.nombre);
      }

      const response = await fetch('/api/alertas/subir', {
        method: 'POST',
        body:   fd,
      });

      if (response.ok) {
        await eliminarPendiente(item.id);

        // Notificar éxito al cliente
        clientes.forEach(client => client.postMessage({
          tipo:    'SYNC_EXITOSO',
          id:      item.id,
          archivo: item.pdfs.map(p => p.nombre).join(', '),
          mensaje: `✅ "${item.pdfs.map(p=>p.nombre).join(', ')}" enviado exitosamente al servidor.`,
        }));
      }
    } catch (error) {
      // Falló de nuevo — se reintentará en el próximo sync
      clientes.forEach(client => client.postMessage({
        tipo:    'SYNC_FALLIDO',
        id:      item.id,
        mensaje: `⚠️ No se pudo sincronizar "${item.pdfs.map(p=>p.nombre).join(', ')}". Reintentando...`,
      }));
    }
  }
}

// ── IndexedDB helpers ─────────────────────────────────────────────────────────
function abrirDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = e => {
      const db = e.target.result;
      if (!db.objectStoreNames.contains(STORE_PENDING)) {
        db.createObjectStore(STORE_PENDING, { keyPath: 'id' });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror   = () => reject(req.error);
  });
}

async function guardarPendiente(data) {
  const db = await abrirDB();
  return new Promise((resolve, reject) => {
    const tx  = db.transaction(STORE_PENDING, 'readwrite');
    const req = tx.objectStore(STORE_PENDING).put(data);
    req.onsuccess = () => resolve();
    req.onerror   = () => reject(req.error);
  });
}

async function obtenerPendientes() {
  const db = await abrirDB();
  return new Promise((resolve, reject) => {
    const tx  = db.transaction(STORE_PENDING, 'readonly');
    const req = tx.objectStore(STORE_PENDING).getAll();
    req.onsuccess = () => resolve(req.result || []);
    req.onerror   = () => reject(req.error);
  });
}

async function eliminarPendiente(id) {
  const db = await abrirDB();
  return new Promise((resolve, reject) => {
    const tx  = db.transaction(STORE_PENDING, 'readwrite');
    const req = tx.objectStore(STORE_PENDING).delete(id);
    req.onsuccess = () => resolve();
    req.onerror   = () => reject(req.error);
  });
}
