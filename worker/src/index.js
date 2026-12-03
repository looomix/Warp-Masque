/**
 * Warp Masque 订阅保护 Worker（可选）
 *
 * 作用：
 *  - 订阅链接带 HMAC 签名 token，可一键轮换；不公开 GitHub Pages 的真实路径。
 *  - 订阅内容缓存到 KV，4 小时过期才回源（回源地址由 Actions 发布）。
 *  - 管理页有密码保护，PBKDF2 加盐存储，登录失败 8 次锁 15 分钟。
 *  - 订阅响应带 profile-update-interval: 4，客户端自动按 4 小时更新。
 *
 * 绑定：KV 命名空间变量名必须为 SUB_KV。
 * 注意：Worker 不负责注册 WARP 设备；账号更新仍由 GitHub Actions 生成订阅后回源。
 */

const CACHE_TTL = 4 * 60 * 60 * 1000;
const LOCK_TTL = 15 * 60 * 1000;
const SESSION_TTL = 7 * 24 * 60 * 60 * 1000;
const COOKIE = "warp_sid";
const MAX_FAILS = 8;

const enc = new TextEncoder();
const dec = new TextDecoder();

function b64u(bytes) {
  let s = "";
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
function unb64u(text) {
  const padded = text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4);
  const bin = atob(padded);
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}
function randomHex(bytes = 16) {
  return Array.from(crypto.getRandomValues(new Uint8Array(bytes)))
    .map((b) => b.toString(16).padStart(2, "0")).join("");
}
async function pbkdf2(password, salt) {
  const key = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]);
  return new Uint8Array(await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt: unb64u(salt), iterations: 150000, hash: "SHA-256" }, key, 256
  ));
}
async function hmac(secret, message) {
  const key = await crypto.subtle.importKey("raw", secret, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(message)));
}
function constantEqual(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a[i] ^ b[i];
  return diff === 0;
}
function esc(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[ch]);
}
function json(body, status = 200, headers = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...headers },
  });
}
function html(body, status = 200) {
  return new Response(body, { status, headers: { "content-type": "text/html; charset=utf-8" } });
}
function redirect(path) {
  return new Response(null, { status: 302, headers: { Location: path } });
}
async function cred(env) {
  const value = await env.SUB_KV.get("auth:cred", "json");
  if (!value || !value.salt || !value.hash) return null;
  return { salt: value.salt, hash: unb64u(value.hash) };
}
function cookieHeader(token) {
  return `warp_sid=${token}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=604800`;
}
async function sessionToken(info) {
  const now = Date.now();
  const payload = b64u(enc.encode(JSON.stringify({
    iat: info.iat || now,
    exp: info.exp || now + SESSION_TTL,
  })));
  const sig = await hmac(info.secret, payload);
  return `${payload}.${b64u(sig)}`;
}
async function validSession(request, info) {
  const raw = (request.headers.get("cookie") || "").split(";").map((s) => s.trim())
    .find((s) => s.startsWith(COOKIE + "="));
  if (!raw) return false;
  const [payload, sig] = raw.slice(COOKIE.length + 1).split(".");
  if (!payload || !sig) return false;
  try {
    const expected = await hmac(info.secret, payload);
    if (!constantEqual(unb64u(sig), expected)) return false;
    const data = JSON.parse(dec.decode(unb64u(payload)));
    return Boolean(data.exp) && data.exp > Date.now();
  } catch {
    return false;  // 损坏 / 伪造的 cookie 一律视为未登录
  }
}
async function adminInfo(request, env) {
  const c = await cred(env);
  if (!c) return null;
  const ok = await validSession(request, { secret: c.hash });
  if (!ok) return null;
  return { secret: c.hash, cred: c };
}
function clientIp(request) {
  return request.headers.get("cf-connecting-ip") || request.headers.get("x-forwarded-for") || "unknown";
}
async function checkLock(env, ip) {
  const locked = await env.SUB_KV.get(`lock:${ip}`);
  return locked === "1";
}

function page(title, inner) {
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title>
<style>body{font:15px/1.6 system-ui,"PingFang SC",sans-serif;max-width:720px;margin:40px auto;padding:0 20px;color:#1f2937}input,button{font:inherit;padding:8px 10px;margin:4px 0;border:1px solid #cbd5e1;border-radius:8px}button{background:#2563eb;color:#fff;border-color:#2563eb;cursor:pointer}code{background:#f1f5f9;padding:2px 6px;border-radius:4px;word-break:break-all}.card{border:1px solid #e2e8f0;border-radius:12px;padding:18px;margin:14px 0}</style></head><body><h1>${title}</h1>${inner}</body></html>`;
}
function setupPage() {
  return page("初始化订阅保护", `<div class="card"><p>首次使用请设置管理密码。密码只以 PBKDF2 哈希 + 随机盐保存。</p>
<form method="post" action="/api/setup"><input type="password" name="password" placeholder="管理密码" required><button>设置密码</button></form></div>`);
}
function loginPage() {
  return page("登录", `<div class="card"><form method="post" action="/api/login"><input type="password" name="password" placeholder="管理密码" required><button>登录</button></form></div>`);
}
function adminPage(config, subUrl) {
  return page("Warp Masque 订阅管理", `
<div class="card"><h2>订阅链接</h2><p><code>${subUrl || "尚未配置回源地址"}</code></p>
<p>链接有效期由 token 决定；轮换后所有旧链接立即失效。</p>
<form method="post" action="/api/rotate"><button>轮换订阅 token</button></form></div>
<div class="card"><h2>回源配置</h2><p>填入 Actions 发布到 Pages 的订阅地址（含随机 token 路径）。Worker 每 4 小时按需回源，不主动注册 WARP 设备。</p>
<form method="post" action="/api/config">
<input name="upstream" placeholder="https://owner.github.io/repo/configs/sub-xxxx.yaml" value="${esc(config.upstream)}" style="width:100%">
<label><input type="checkbox" name="basicAuth" ${config.basicAuth ? "checked" : ""}> 回源地址需要 Basic Auth（可选）</label>
<input name="upstreamUser" placeholder="Basic Auth 用户名（可选）" value="${esc(config.upstreamUser)}" style="width:100%">
<input name="upstreamPass" type="password" placeholder="Basic Auth 密码（可选）" value="${esc(config.upstreamPass)}" style="width:100%">
<button>保存</button></form></div>
<div class="card"><h2>操作</h2><form method="post" action="/api/refresh"><button>立即刷新缓存</button></form>
<form method="post" action="/api/logout"><button>退出登录</button></form></div>`);
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === "/" || path === "/login") {
      const c = await cred(env);
      if (!c) return html(setupPage());
      if (!(await validSession(request, { secret: c.hash }))) return html(loginPage());
      const config = (await env.SUB_KV.get("config", "json")) || {};
      const subUrl = config.subToken ? `${url.origin}/sub?token=${config.subToken}` : "";
      return html(adminPage(config, subUrl));
    }

    if (path === "/api/setup" && request.method === "POST") {
      if (await cred(env)) return json({ error: "已初始化" }, 400);
      const form = await request.formData();
      const password = String(form.get("password") || "");
      if (password.length < 8) return json({ error: "密码至少 8 位" }, 400);
      const salt = b64u(crypto.getRandomValues(new Uint8Array(16)));
      const hash = b64u(await pbkdf2(password, salt));
      await env.SUB_KV.put("auth:cred", JSON.stringify({ salt, hash }));
      const token = await sessionToken({ secret: unb64u(hash), iat: Date.now() });
      return new Response(null, {
        status: 302,
        headers: { Location: "/", "Set-Cookie": cookieHeader(token) },
      });
    }

    if (path === "/api/login" && request.method === "POST") {
      const ip = clientIp(request);
      if (await checkLock(env, ip)) return json({ error: "尝试次数过多，15 分钟后重试" }, 429);
      const c = await cred(env);
      const form = await request.formData();
      const password = String(form.get("password") || "");
      const ok = c && constantEqual(await pbkdf2(password, c.salt), c.hash);
      if (!ok) {
        const key = `fail:${ip}`;
        const count = Number((await env.SUB_KV.get(key)) || 0) + 1;
        await env.SUB_KV.put(key, String(count), { expirationTtl: 3600 });
        if (count >= MAX_FAILS) {
          await env.SUB_KV.put(`lock:${ip}`, "1", { expirationTtl: LOCK_TTL / 1000 });
          // 计数与锁一起清掉，否则 15 分钟解锁后第一次输错就又满 8 次、立刻再锁，
          // 实际等于永久封禁该 IP。
          await env.SUB_KV.delete(key);
        }
        return json({ error: "密码错误" }, 401);
      }
      await env.SUB_KV.delete(`fail:${ip}`);
      const token = await sessionToken({ secret: c.hash, iat: Date.now() });
      return new Response(null, {
        status: 302,
        headers: { Location: "/", "Set-Cookie": cookieHeader(token) },
      });
    }

    if (path === "/api/logout") {
      return new Response(null, { status: 302, headers: { Location: "/login", "Set-Cookie": `${COOKIE}=; Path=/; Max-Age=0` } });
    }

    if (path.startsWith("/api/")) {
      const info = await adminInfo(request, env);
      if (!info) return json({ error: "未登录" }, 401);
      const config = (await env.SUB_KV.get("config", "json")) || {};

      if (path === "/api/config" && request.method === "POST") {
        const form = await request.formData();
        config.upstream = String(form.get("upstream") || "").trim();
        config.basicAuth = form.get("basicAuth") === "on";
        config.upstreamUser = String(form.get("upstreamUser") || "");
        config.upstreamPass = String(form.get("upstreamPass") || "");
        if (!/^https:\/\//.test(config.upstream)) return json({ error: "回源地址必须是 https" }, 400);
        if (!config.subToken) config.subToken = await hmac(info.secret, randomHex(16)).then(b64u);
        await env.SUB_KV.put("config", JSON.stringify(config));
        await env.SUB_KV.delete("cache:sub");
        return redirect("/");
      }
      if (path === "/api/rotate" && request.method === "POST") {
        config.subToken = await hmac(info.secret, randomHex(16)).then(b64u);
        await env.SUB_KV.put("config", JSON.stringify(config));
        await env.SUB_KV.delete("cache:sub");
        return redirect("/");
      }
      if (path === "/api/refresh" && request.method === "POST") {
        await env.SUB_KV.delete("cache:sub");
        return redirect("/");
      }
      return json({ error: "未知接口" }, 404);
    }

    if (path === "/sub") {
      const config = (await env.SUB_KV.get("config", "json")) || {};
      const given = url.searchParams.get("token") || "";
      if (!config.subToken || !constantEqual(enc.encode(given), enc.encode(config.subToken))) {
        return new Response("Not Found", { status: 404 });
      }
      let cached = await env.SUB_KV.get("cache:sub", "json");
      const stale = !cached || Date.now() - cached.fetchedAt > CACHE_TTL;
      if (stale) {
        const lock = await env.SUB_KV.get("lock:refresh");
        if (!lock && config.upstream) {
          await env.SUB_KV.put("lock:refresh", "1", { expirationTtl: 60 });
          try {
            const headers = {};
            // Basic Auth 仅保存在 KV 中，不出现在订阅链接里
            if (config.basicAuth && config.upstreamUser) {
              headers.Authorization = "Basic " + btoa(`${config.upstreamUser}:${config.upstreamPass}`);
            }
            const res = await fetch(config.upstream, { headers, cf: { cacheTtl: 0 } });
            if (!res.ok) throw new Error("upstream " + res.status);
            const text = await res.text();
            if (!text.includes("type: masque")) throw new Error("upstream 不是 MASQUE 订阅");
            cached = { text, fetchedAt: Date.now() };
            await env.SUB_KV.put("cache:sub", JSON.stringify(cached));
          } catch (err) {
            if (!cached) return new Response("Upstream unavailable", { status: 503 });
          } finally {
            await env.SUB_KV.delete("lock:refresh");
          }
        }
      }
      // 缓存为空时分两种：还没配回源地址 / 别的请求正在回源。都用 503 表示可重试，
      // 不要用 404 误导成"订阅不存在"。
      if (!cached) {
        if (!config.upstream) return new Response("Upstream not configured", { status: 503 });
        return new Response("Refreshing", { status: 503, headers: { "retry-after": "5" } });
      }
      return new Response(cached.text, {
        headers: {
          "content-type": "text/yaml; charset=utf-8",
          "profile-update-interval": "4",
          "cache-control": "no-store",
        },
      });
    }

    return new Response("Not Found", { status: 404 });
  },
};
