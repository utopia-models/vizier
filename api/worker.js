// Eagle Live backend Worker (fleet#12798, fleet#12795), routed on eagle-live.utopiamodels.ai/api/* and /checkout (api/wrangler.jsonc; the page itself is
// the products-site worker in utopia-models/sites, untouched). GET /checkout?seats=N opens a Stripe Checkout session for the Eagle Live per-seat price and
// 303-redirects to it; Copied from Stripe's own per-seat example
// (https://docs.stripe.com/payments/checkout/how-checkout-works, mode=subscription, line_items[0][quantity]=seats, adjustable quantity).
// Config (set by the deploy, never in this repo):
//   STRIPE_SECRET_KEY  secret, `wrangler secret put STRIPE_SECRET_KEY -c api/wrangler.jsonc` (Utopia Models, Inc., svc/stripe-api;
//                      an sk_test_ key gives a test-mode session, an sk_live_ key a live one)
//   EAGLE_LIVE_PRICE_ID    var, the $49/user/month recurring Price the Travis finance desk created under Product "Eagle Live"
//                      (metadata stream=utopia product=eagle-live)
// Without both, /checkout sends the buyer to the booking page instead of a broken button.
//
// Backend for the page buttons (fleet#12795, documented in the eagle-live README):
//   POST /api/waitlist {email, plan?, source?, company?}  -> {ok, already, count}  the shared Eagle Eye waitlist table (Durable Object
//        class Waitlist of the eagleeye-site worker, bound here by script_name), product=eagle-live; email validated, 10 per IP per hour
//   GET  /api/waitlist/count                              -> {count}               public count of Eagle Live rows
//   POST /api/checkout {seats?}                           -> {url}                 a Stripe Checkout session (same session as GET /checkout)
//   POST /api/stripe/webhook                              Stripe -> subscription rows (Durable Object Subscriptions, SQLite): id, status,
//        quantity, customer, email, metadata stream/product; signature checked with STRIPE_WEBHOOK_SECRET (HMAC-SHA256, 5 min tolerance)
//   GET  /api/subscriptions[?id=sub_x]                    operator readback, Bearer WAITLIST_ADMIN_TOKEN (404 until that secret is set)
// Secrets: STRIPE_WEBHOOK_SECRET, WAITLIST_ADMIN_TOKEN (wrangler secret put ... -c api/wrangler.jsonc).
const BOOK = 'https://utopiamodels.ai/call?c=eagle-live';
const MAX_SEATS = 500;

export function seatsFrom(url) {
  const n = Number.parseInt(url.searchParams.get('seats') || '1', 10);
  return Number.isFinite(n) ? Math.min(Math.max(n, 1), MAX_SEATS) : 1;
}

export function sessionForm(origin, priceId, seats) {
  const f = new URLSearchParams();
  f.set('mode', 'subscription');
  f.set('line_items[0][price]', priceId);
  f.set('line_items[0][quantity]', String(seats));
  f.set('line_items[0][adjustable_quantity][enabled]', 'true');
  f.set('line_items[0][adjustable_quantity][minimum]', '1');
  f.set('line_items[0][adjustable_quantity][maximum]', String(MAX_SEATS));
  f.set('allow_promotion_codes', 'true');
  f.set('billing_address_collection', 'auto');
  f.set('metadata[stream]', 'utopia');
  f.set('metadata[product]', 'eagle-live');
  f.set('subscription_data[metadata][stream]', 'utopia');
  f.set('subscription_data[metadata][product]', 'eagle-live');
  f.set('success_url', `${origin}/?checkout=success&session_id={CHECKOUT_SESSION_ID}#pricing`);
  f.set('cancel_url', `${origin}/?checkout=cancel#pricing`);
  return f;
}

// One Stripe call for both /checkout (redirect) and /api/checkout (JSON): returns {url} or {error, status}.
async function createSession(origin, seats, env) {
  const r = await fetch('https://api.stripe.com/v1/checkout/sessions', {
    method: 'POST',
    headers: { Authorization: `Bearer ${env.STRIPE_SECRET_KEY}`, 'Content-Type': 'application/x-www-form-urlencoded' },
    body: sessionForm(origin, env.EAGLE_LIVE_PRICE_ID, seats),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok || !j.url) { console.log('eagle-live checkout: stripe', r.status, j.error && j.error.message); return { error: true }; }
  return { url: j.url, id: j.id };
}

async function checkout(request, env) {
  const url = new URL(request.url);
  if (!env.STRIPE_SECRET_KEY || !env.EAGLE_LIVE_PRICE_ID) return Response.redirect(BOOK, 302);
  const s = await createSession(url.origin, seatsFrom(url), env);
  if (s.error) return new Response('Checkout is not available right now. Book a call instead: ' + BOOK, { status: 502, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  return Response.redirect(s.url, 303);
}

// ---- waitlist -----------------------------------------------------------------------------------------------------------------------
export const EMAIL = /^[^\s@<>()",;:]{1,64}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;
const HOSTS = ['eagle-live.utopiamodels.ai', 'eaglelive.sh', 'www.eaglelive.sh'];
const JSON_HEADERS = { 'Cache-Control': 'no-store' };
const json = (obj, status = 200, extra = {}) => Response.json(obj, { status, headers: { ...JSON_HEADERS, ...extra } });

export async function sha256hex(text) {
  const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');
}

function corsFor(request) {
  const o = request.headers.get('Origin');
  let h = null; try { h = o ? new URL(o).host : null; } catch (_) { h = 'invalid'; }
  return { host: h, headers: h && HOSTS.includes(h) ? { 'Access-Control-Allow-Origin': o, 'Access-Control-Allow-Methods': 'GET, POST, OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type', Vary: 'Origin' } : {} };
}

async function readBody(request) {
  try {
    const type = request.headers.get('Content-Type') || '';
    return type.includes('application/json') ? await request.json() : Object.fromEntries(await request.formData());
  } catch (_) { return null; }
}

async function waitlist(request, env, pathname) {
  if (!env.WAITLIST) return json({ ok: false, error: 'waitlist not configured' }, 503);
  const cors = corsFor(request);
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: { ...cors.headers, ...JSON_HEADERS } });
  const stub = env.WAITLIST.get(env.WAITLIST.idFromName('hosted-cloud'));
  if (request.method === 'GET' || request.method === 'HEAD') {
    const { count } = await (await stub.fetch('https://waitlist/count?product=eagle-live')).json();
    return json({ count, at: new Date().toISOString() }, 200, { 'Access-Control-Allow-Origin': '*' });
  }
  if (request.method !== 'POST' || pathname === '/api/waitlist/count') return json({ error: 'method not allowed' }, 405, { Allow: 'GET, POST, OPTIONS' });
  if (cors.host && !Object.keys(cors.headers).length && cors.host !== new URL(request.url).host) return json({ ok: false, error: 'cross-site post refused' }, 403);
  const body = await readBody(request);
  if (!body) return json({ ok: false, error: 'unreadable form' }, 400, cors.headers);
  const email = String(body.email || '').trim().toLowerCase();
  if (String(body.company || '').trim()) {   // honeypot filled: answer like a success, store nothing
    const { count } = await (await stub.fetch('https://waitlist/count?product=eagle-live')).json();
    return json({ ok: true, already: false, count }, 200, cors.headers);
  }
  if (email.length > 254 || !EMAIL.test(email)) return json({ ok: false, error: 'That does not look like an email address.' }, 400, cors.headers);
  const ip = await sha256hex(`eagleeye-waitlist:${request.headers.get('CF-Connecting-IP') || ''}`);
  const r = await stub.fetch('https://waitlist/add', { method: 'POST', body: JSON.stringify({ email, product: 'eagle-live', plan: body.plan || 'pro', source: body.source || new URL(request.url).hostname, ip }) });
  return new Response(r.body, { status: r.status, headers: { 'Content-Type': 'application/json', ...JSON_HEADERS, ...cors.headers } });
}

async function apiCheckout(request, env) {
  const cors = corsFor(request);
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: { ...cors.headers, ...JSON_HEADERS } });
  if (request.method !== 'POST') return json({ error: 'method not allowed' }, 405, { Allow: 'POST, OPTIONS' });
  if (!env.STRIPE_SECRET_KEY || !env.EAGLE_LIVE_PRICE_ID) return json({ ok: false, error: 'checkout not configured', book: BOOK }, 503, cors.headers);
  const body = (await readBody(request)) || {};
  const u = new URL(request.url); u.searchParams.set('seats', String(body.seats || 1));
  const s = await createSession(u.origin, seatsFrom(u), env);
  if (s.error) return json({ ok: false, error: 'checkout unavailable', book: BOOK }, 502, cors.headers);
  return json({ ok: true, url: s.url, session: s.id }, 200, cors.headers);
}

// ---- Stripe webhook -> subscription rows --------------------------------------------------------------------------------------------
// Signature scheme: https://docs.stripe.com/webhooks#verify-manually  (header t=<unix>,v1=<hmac>; hmac = HMAC-SHA256(secret, `${t}.${raw}`)).
export async function verifyStripe(raw, header, secret, now = Date.now() / 1000) {
  const parts = Object.fromEntries(String(header || '').split(',').map(kv => kv.split('=')));
  const t = Number(parts.t); const v1 = String(header || '').split(',').filter(x => x.startsWith('v1=')).map(x => x.slice(3));
  if (!secret || !t || !v1.length || Math.abs(now - t) > 300) return false;
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const mac = [...new Uint8Array(await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(`${t}.${raw}`)))].map(b => b.toString(16).padStart(2, '0')).join('');
  return v1.some(c => c.length === mac.length && [...c].reduce((d, ch, i) => d | (ch.charCodeAt(0) ^ mac.charCodeAt(i)), 0) === 0);
}

export class Subscriptions {
  constructor(state) {
    this.sql = state.storage.sql;
    this.sql.exec(`CREATE TABLE IF NOT EXISTS subscriptions (id TEXT PRIMARY KEY, status TEXT, quantity INTEGER, customer TEXT, email TEXT, price_id TEXT, stream TEXT, product TEXT, mode TEXT, updated_at TEXT NOT NULL)`);
    this.sql.exec(`CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, type TEXT, at TEXT NOT NULL)`);
  }
  async fetch(request) {
    const { pathname, searchParams } = new URL(request.url);
    if (request.method === 'GET') {
      const id = searchParams.get('id');
      const rows = id ? this.sql.exec('SELECT * FROM subscriptions WHERE id = ?', id).toArray() : this.sql.exec('SELECT * FROM subscriptions ORDER BY updated_at DESC LIMIT 100').toArray();
      return Response.json({ rows });
    }
    const { event } = await request.json();
    if (this.sql.exec('SELECT 1 FROM events WHERE id = ?', event.id).toArray().length) return Response.json({ ok: true, duplicate: true });
    this.sql.exec('INSERT INTO events (id, type, at) VALUES (?, ?, ?)', event.id, event.type, new Date().toISOString());
    const o = event.data && event.data.object || {};
    let row = null;
    if (event.type === 'checkout.session.completed' && o.mode === 'subscription' && o.subscription) {
      row = { id: o.subscription, status: 'checkout_completed', quantity: null, customer: o.customer, email: (o.customer_details && o.customer_details.email) || o.customer_email || null, price_id: null, stream: (o.metadata || {}).stream, product: (o.metadata || {}).product };
    } else if (event.type.startsWith('customer.subscription.')) {
      const item = (o.items && o.items.data && o.items.data[0]) || {};
      row = { id: o.id, status: event.type === 'customer.subscription.deleted' ? 'canceled' : o.status, quantity: item.quantity ?? o.quantity ?? null, customer: o.customer, email: null, price_id: item.price && item.price.id, stream: (o.metadata || {}).stream, product: (o.metadata || {}).product };
    }
    if (!row || (row.product && row.product !== 'eagle-live')) return Response.json({ ok: true, ignored: event.type });
    this.sql.exec(`INSERT INTO subscriptions (id, status, quantity, customer, email, price_id, stream, product, mode, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(id) DO UPDATE SET status = CASE WHEN excluded.status = 'checkout_completed' THEN subscriptions.status ELSE excluded.status END, quantity = COALESCE(excluded.quantity, quantity), customer = COALESCE(excluded.customer, customer),
      email = COALESCE(excluded.email, email), price_id = COALESCE(excluded.price_id, price_id), stream = COALESCE(excluded.stream, stream),
      product = COALESCE(excluded.product, product), mode = excluded.mode, updated_at = excluded.updated_at`,
      row.id, row.status, row.quantity, row.customer, row.email, row.price_id, row.stream, row.product, event.livemode ? 'live' : 'test', new Date().toISOString());
    return Response.json({ ok: true, recorded: row.id });
  }
}

async function stripeWebhook(request, env) {
  if (request.method !== 'POST') return json({ error: 'method not allowed' }, 405, { Allow: 'POST' });
  if (!env.SUBS || !env.STRIPE_WEBHOOK_SECRET) return json({ error: 'webhook not configured' }, 503);
  const raw = await request.text();
  if (!(await verifyStripe(raw, request.headers.get('Stripe-Signature'), env.STRIPE_WEBHOOK_SECRET))) return json({ error: 'bad signature' }, 400);
  const r = await env.SUBS.get(env.SUBS.idFromName('eagle-live')).fetch('https://subs/event', { method: 'POST', body: JSON.stringify({ event: JSON.parse(raw) }) });
  return new Response(r.body, { status: r.status, headers: { 'Content-Type': 'application/json', ...JSON_HEADERS } });
}

async function subscriptionsRead(request, env) {
  if (!env.WAITLIST_ADMIN_TOKEN || !env.SUBS) return new Response('Not found', { status: 404 });
  const auth = request.headers.get('Authorization') || '';
  const [a, b] = await Promise.all([sha256hex(auth.slice(7)), sha256hex(env.WAITLIST_ADMIN_TOKEN)]);
  if (!auth.startsWith('Bearer ') || a !== b) return json({ error: 'unauthorized' }, 401);
  const id = new URL(request.url).searchParams.get('id');
  const r = await env.SUBS.get(env.SUBS.idFromName('eagle-live')).fetch('https://subs/read' + (id ? `?id=${encodeURIComponent(id)}` : ''));
  return new Response(r.body, { status: r.status, headers: { 'Content-Type': 'application/json', ...JSON_HEADERS } });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === '/api/waitlist' || url.pathname === '/api/waitlist/count') return waitlist(request, env, url.pathname);
    if (url.pathname === '/api/checkout') return apiCheckout(request, env);
    if (url.pathname === '/api/stripe/webhook') return stripeWebhook(request, env);
    if (url.pathname === '/api/subscriptions') return subscriptionsRead(request, env);
    if (url.pathname === '/checkout' || url.pathname === '/checkout/') {
      if (request.method !== 'GET' && request.method !== 'POST') return new Response('Method not allowed', { status: 405 });
      return checkout(request, env);
    }
    return new Response('Not found', { status: 404 });
  },
};
