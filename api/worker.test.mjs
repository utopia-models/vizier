// node api/worker.test.mjs: the /checkout Worker builds a per-seat subscription session and falls back to booking when unconfigured.
import assert from 'node:assert/strict';
import worker, { seatsFrom, sessionForm } from './worker.js';

assert.equal(seatsFrom(new URL('https://x/checkout')), 1);
assert.equal(seatsFrom(new URL('https://x/checkout?seats=7')), 7);
assert.equal(seatsFrom(new URL('https://x/checkout?seats=0')), 1);
assert.equal(seatsFrom(new URL('https://x/checkout?seats=abc')), 1);
assert.equal(seatsFrom(new URL('https://x/checkout?seats=99999')), 500);
const f = sessionForm('https://eagle-live.utopiamodels.ai', 'price_123', 3);
assert.equal(f.get('mode'), 'subscription');
assert.equal(f.get('line_items[0][price]'), 'price_123');
assert.equal(f.get('line_items[0][quantity]'), '3');
assert.equal(f.get('line_items[0][adjustable_quantity][enabled]'), 'true');
assert.equal(f.get('metadata[product]'), 'eagle-live');

const assets = { fetch: async () => new Response('page') };
let r = await worker.fetch(new Request('https://eagle-live.utopiamodels.ai/checkout'), { ASSETS: assets });
assert.equal(r.status, 302);
assert.equal(r.headers.get('location'), 'https://utopiamodels.ai/call?c=eagle-live');
r = await worker.fetch(new Request('https://eagle-live.utopiamodels.ai/other'), { ASSETS: assets });
assert.equal(r.status, 404);

const real = globalThis.fetch;
let sent;
globalThis.fetch = async (u, init) => { sent = { u, init }; return new Response(JSON.stringify({ url: 'https://checkout.stripe.com/c/pay/cs_test_x' }), { status: 200 }); };
r = await worker.fetch(new Request('https://eagle-live.utopiamodels.ai/checkout?seats=4'), { ASSETS: assets, STRIPE_SECRET_KEY: 'sk_test_x', EAGLE_LIVE_PRICE_ID: 'price_v' });
globalThis.fetch = real;
assert.equal(r.status, 303);
assert.equal(r.headers.get('location'), 'https://checkout.stripe.com/c/pay/cs_test_x');
assert.equal(sent.u, 'https://api.stripe.com/v1/checkout/sessions');
assert.equal(new URLSearchParams(sent.init.body.toString()).get('line_items[0][quantity]'), '4');
console.log('ok eagle-live worker');

// ---- backend (fleet#12795): waitlist, /api/checkout, webhook signature, subscription rows
import { verifyStripe, Subscriptions } from './worker.js';
const hmac = async (secret, text) => { const k = await crypto.subtle.importKey('raw', new TextEncoder().encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']); return [...new Uint8Array(await crypto.subtle.sign('HMAC', k, new TextEncoder().encode(text)))].map(b => b.toString(16).padStart(2, '0')).join(''); };
const now = Math.floor(Date.now() / 1000);
const sig = `t=${now},v1=${await hmac('whsec_t', `${now}.{"a":1}`)}`;
assert.equal(await verifyStripe('{"a":1}', sig, 'whsec_t'), true);
assert.equal(await verifyStripe('{"a":2}', sig, 'whsec_t'), false);
assert.equal(await verifyStripe('{"a":1}', sig, 'whsec_other'), false);
assert.equal(await verifyStripe('{"a":1}', `t=${now - 1000},v1=${await hmac('whsec_t', `${now - 1000}.{"a":1}`)}`, 'whsec_t'), false);

const adds = [];
const WAITLIST = { idFromName: () => 'x', get: () => ({ fetch: async (u, init) => { if (init && init.body) adds.push(JSON.parse(init.body)); return Response.json({ ok: true, already: false, count: 1, n: u }); } }) };
const post = (path, body, headers = {}) => new Request('https://eagle-live.utopiamodels.ai' + path, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body) });
r = await worker.fetch(post('/api/waitlist', { email: 'Me@Example.com', source: 'pricing' }, { Origin: 'https://eaglelive.sh' }), { WAITLIST });
assert.equal(r.status, 200); assert.equal(r.headers.get('access-control-allow-origin'), 'https://eaglelive.sh');
assert.deepEqual([adds[0].email, adds[0].product, adds[0].source], ['me@example.com', 'eagle-live', 'pricing']);
r = await worker.fetch(post('/api/waitlist', { email: 'nope' }), { WAITLIST }); assert.equal(r.status, 400);
r = await worker.fetch(post('/api/waitlist', { email: 'a@b.co' }, { Origin: 'https://evil.example' }), { WAITLIST }); assert.equal(r.status, 403);
const n = adds.length; r = await worker.fetch(post('/api/waitlist', { email: 'a@b.co', company: 'bot' }), { WAITLIST }); assert.equal(r.status, 200); assert.equal(adds.length, n);
r = await worker.fetch(post('/api/checkout', { seats: 2 }), { ASSETS: assets }); assert.equal(r.status, 503);
globalThis.fetch = async () => new Response(JSON.stringify({ url: 'https://checkout.stripe.com/c/pay/cs_test_y', id: 'cs_test_y' }), { status: 200 });
r = await worker.fetch(post('/api/checkout', { seats: 2 }), { STRIPE_SECRET_KEY: 'sk_test_x', EAGLE_LIVE_PRICE_ID: 'price_v' });
globalThis.fetch = real; assert.deepEqual(await r.json(), { ok: true, url: 'https://checkout.stripe.com/c/pay/cs_test_y', session: 'cs_test_y' });

const wh = async (obj, secret = 'whsec_t') => { const raw = JSON.stringify(obj); const t = Math.floor(Date.now() / 1000); return new Request('https://eagle-live.utopiamodels.ai/api/stripe/webhook', { method: 'POST', headers: { 'Stripe-Signature': `t=${t},v1=${await hmac(secret, `${t}.${raw}`)}` }, body: raw }); };
const recorded = [];
const SUBS = { idFromName: () => 's', get: () => ({ fetch: async (u, init) => { recorded.push(JSON.parse(init.body).event.type); return Response.json({ ok: true }); } }) };
r = await worker.fetch(await wh({ id: 'evt_1', type: 'customer.subscription.created' }), { SUBS, STRIPE_WEBHOOK_SECRET: 'whsec_t' }); assert.equal(r.status, 200);
r = await worker.fetch(await wh({ id: 'evt_1', type: 'x' }, 'wrong'), { SUBS, STRIPE_WEBHOOK_SECRET: 'whsec_t' }); assert.equal(r.status, 400);
assert.deepEqual(recorded, ['customer.subscription.created']);
assert.equal(typeof Subscriptions, 'function');
console.log('ok eagle-live backend');
