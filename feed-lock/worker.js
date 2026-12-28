// Puts a username and password in front of the podcast bucket (HTTP Basic Auth, which Overcast supports).
// Bindings: BUCKET (R2), FEED_USER (text), FEED_PASSWORD (secret). Setup is in the README.
const PUBLIC = /https:\/\/pub-[a-z0-9]+\.r2\.dev\/[^/"<\s]+\//g;
const NAME = /^[A-Za-z0-9_-]+\.(xml|mp3|jpg)$/;
const text = (body, status, headers = {}) =>
  new Response(body, { status, headers: { "content-type": "text/plain", "cache-control": "no-store", ...headers } });

async function same(a, b) {
  const enc = new TextEncoder();
  const [x, y] = (await Promise.all([a, b].map(s => crypto.subtle.digest("SHA-256", enc.encode(s))))).map(d => new Uint8Array(d));
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

async function allowed(request, env) {
  const [kind, value] = (request.headers.get("authorization") || "").split(" ");
  if (!/^basic$/i.test(kind) || !value) return false;
  let given;
  try { given = new TextDecoder().decode(Uint8Array.from(atob(value), c => c.charCodeAt(0))); } catch { return false; }
  return same(given, `${env.FEED_USER}:${env.FEED_PASSWORD}`);
}

export default {
  async fetch(request, env) {
    if (!["GET", "HEAD"].includes(request.method)) return text("Method not allowed", 405, { allow: "GET, HEAD" });
    if (!env.FEED_PASSWORD) return text("Not set up yet: add the FEED_PASSWORD secret.", 503);
    const url = new URL(request.url), name = url.pathname.slice(1);
    const art = /^cover-[a-f0-9]+\.jpg$/.test(name); // artwork is fetched without a password, and isn't private
    if (!art && !(await allowed(request, env)))
      return text("Password needed", 401, { "www-authenticate": 'Basic realm="Vibecasts", charset="UTF-8"' });
    if (!NAME.test(name)) return text("Not found", 404);

    const folder = (await env.BUCKET.list({ limit: 1 })).objects[0]?.key.split("/")[0];
    const key = `${folder}/${name}`;
    if (name.endsWith(".xml")) {
      const o = await env.BUCKET.get(key);
      if (!o) return text("Not found", 404);
      const body = (await o.text()).replace(PUBLIC, `${url.origin}/`); // the feed is small
      return new Response(request.method === "HEAD" ? null : body,
        { headers: { "content-type": "application/rss+xml; charset=utf-8", "cache-control": "private, no-cache" } });
    }
    const headers = o => {
      const h = new Headers();
      o.writeHttpMetadata(h);
      h.set("etag", o.httpEtag); h.set("accept-ranges", "bytes");
      h.set("cache-control", art ? "public, max-age=86400" : "private, max-age=86400");
      return h;
    };
    if (request.method === "HEAD") {
      const o = await env.BUCKET.head(key);
      if (!o) return text("Not found", 404);
      const h = headers(o); h.set("content-length", String(o.size));
      return new Response(null, { headers: h });
    }
    const m = /^bytes=(\d*)-(\d*)$/.exec(request.headers.get("range") || "");
    if (!m || (!m[1] && !m[2])) {
      const o = await env.BUCKET.get(key);
      if (!o) return text("Not found", 404);
      const h = headers(o); h.set("content-length", String(o.size));
      return new Response(o.body, { headers: h });
    }
    const info = await env.BUCKET.head(key);
    if (!info) return text("Not found", 404);
    const start = m[1] ? Number(m[1]) : Math.max(0, info.size - Number(m[2]));
    const end = m[1] && m[2] ? Math.min(Number(m[2]), info.size - 1) : info.size - 1;
    if (start > end) return text("Bad range", 416, { "content-range": `bytes */${info.size}` });
    const o = await env.BUCKET.get(key, { range: { offset: start, length: end - start + 1 } });
    if (!o) return text("Not found", 404);
    const h = headers(o);
    h.set("content-range", `bytes ${start}-${end}/${info.size}`); h.set("content-length", String(end - start + 1));
    return new Response(o.body, { status: 206, headers: h });
  },
};
