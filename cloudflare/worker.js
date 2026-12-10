// Servizio Cloudflare per le notifiche della webapp Sentiment & COT.
// Salva gli "indirizzi" dei telefoni che attivano le notifiche (KV: SUBS)
// e li dà solo a GitHub (che conosce PUSH_TOKEN).
const CORS = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET,POST,OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type,Authorization' };
const json = (d, s = 200) => new Response(JSON.stringify(d), { status: s, headers: { 'Content-Type': 'application/json', ...CORS } });
async function id(endpoint) {
  const h = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint));
  return [...new Uint8Array(h)].map(b => b.toString(16).padStart(2, '0')).join('');
}
export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (req.method === 'OPTIONS') return new Response(null, { headers: CORS });
    const authed = req.headers.get('Authorization') === `Bearer ${env.PUSH_TOKEN}`;

    if (url.pathname === '/subscribe' && req.method === 'POST') {
      const sub = await req.json().catch(() => null);
      if (!sub || typeof sub.endpoint !== 'string' || !sub.endpoint.startsWith('https://') || !sub.keys?.p256dh || !sub.keys?.auth)
        return json({ error: 'iscrizione non valida' }, 400);
      await env.SUBS.put(await id(sub.endpoint), JSON.stringify({ endpoint: sub.endpoint, keys: { p256dh: sub.keys.p256dh, auth: sub.keys.auth } }));
      return json({ ok: true });
    }
    if (url.pathname === '/subs' && req.method === 'GET') {
      if (!authed) return json({ error: 'non autorizzato' }, 401);
      const out = [];
      let cursor;
      do {
        const page = await env.SUBS.list({ cursor });
        for (const k of page.keys) { const v = await env.SUBS.get(k.name); if (v) out.push(JSON.parse(v)); }
        cursor = page.list_complete ? undefined : page.cursor;
      } while (cursor);
      return json(out);
    }
    if (url.pathname === '/unsubscribe' && req.method === 'POST') {
      if (!authed) return json({ error: 'non autorizzato' }, 401);
      const { endpoint } = await req.json().catch(() => ({}));
      if (endpoint) await env.SUBS.delete(await id(endpoint));
      return json({ ok: true });
    }
    return json({ ok: true, servizio: 'Sentiment & COT notifiche' });
  },
};
