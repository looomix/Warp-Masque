(() => {
  "use strict";

  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => Array.from(document.querySelectorAll(selector));

  /* ---------------------------------------------------------------- 仓库信息 */

  const FALLBACK = { owner: "looomix", repo: "Warp-Masque" };

  function repoInfo() {
    const match = /^([\w-]+)\.github\.io$/i.exec(location.hostname || "");
    if (match) {
      const owner = match[1];
      const segment = location.pathname.split("/").filter(Boolean)[0];
      if (!segment || segment === `${owner}.github.io`) return { owner, repo: `${owner}.github.io` };
      return { owner, repo: segment };
    }
    return FALLBACK;
  }

  const REPO = repoInfo();
  const USER_SITE = REPO.repo === `${REPO.owner}.github.io`;
  const PAGES_BASE = USER_SITE ? `https://${REPO.owner}.github.io` : `https://${REPO.owner}.github.io/${REPO.repo}`;
  const RAW_BASE = `https://raw.githubusercontent.com/${REPO.owner}/${REPO.repo}/main`;
  const JSD_BASE = `https://cdn.jsdelivr.net/gh/${REPO.owner}/${REPO.repo}@main`;
  const ACTIONS_URL = `https://github.com/${REPO.owner}/${REPO.repo}/actions/workflows/generate-warp.yml`;
  const REPO_URL = `https://github.com/${REPO.owner}/${REPO.repo}`;
  const AUTO_CLEAR_MS = 60_000;
  const KERNEL_HINT = "MASQUE 出站需要 Mihomo Alpha 内核（>= 1.19.0-alpha），稳定版会报 unknown proxy type";
  const FRONT_GROUP = "🧩 前置跳";
  const TEST_URL = "https://cloudflare.com/cdn-cgi/trace";
  const LS_ACCOUNT = "warpgen.hide.account.v1";
  const LS_ADDR = "warpgen.hide.addr.v1";
  const LS_LIBRARY = "warpgen.accounts.v1";
  const LS_LIBRARY_SELECTED = "warpgen.account.selected.v1";
  const LS_WIZARD = "warpgen.wizard.v1";
  const AI_DOMAINS = [
    "chatgpt.com", "openai.com", "oaistatic.com", "oaiusercontent.com",
    "anthropic.com", "claude.ai", "claudeusercontent.com",
    "gemini.google.com", "aistudio.google.com", "generativelanguage.googleapis.com",
    "notebooklm.google.com", "x.ai", "grok.com", "perplexity.ai", "mistral.ai",
    "cohere.ai", "groq.com", "openrouter.ai", "cursor.com", "windsurf.com",
    "deepseek.com", "kimi.com", "zhipuai.cn", "dashscope.aliyuncs.com",
    "huggingface.co", "replicate.com",
  ];
  const FALLBACK_ENDPOINTS = {
    v4: ["162.159.198.1", "162.159.198.2", "162.159.199.1", "162.159.199.2"],
    v6: ["2606:4700:103::1", "2606:4700:103::2", "2606:4700:104::1", "2606:4700:104::2"],
    ports: [443, 500, 1701, 4500, 4443, 8443, 8095],
    h2_v4: ["162.159.198.3", "162.159.198.90", "162.159.198.171", "162.159.198.254"],
    h2_v6: [],
    h2_ports: [443, 8443, 2053, 2096, 2087, 2083],
    known_bad_segments: ["162.159.194", "162.159.196", "162.159.197", "162.159.204", "2606:4700:102", "2606:4700:105"],
    sni_candidates: ["www.cloudflareaccess.com", "speed.cloudflare.com", "zt-masque.cloudflareclient.com"],
  };

  const state = {
    account: null,
    canonicalYaml: "",
    manualOverride: false,
    outputs: { yaml: "", links: "" },
    tab: "yaml",
    health: null,
    healthHistory: [],
    meta: null,
    subscription: null,
    endpoints: FALLBACK_ENDPOINTS,
    template: "",
    templateSource: "configs/base-template.yaml",
    wizard: { generate: false, subscribe: false, check: false },
  };
  let clearTimer = null;
  let clearDeadline = 0;
  let started = false;

  const pemBody = (value) => String(value || "").replace(/-----BEGIN PUBLIC KEY-----|-----END PUBLIC KEY-----/g, "").replace(/\s/g, "");
  const q = (value) => {
    const text = String(value);
    return /[: ]/.test(text) ? `"${text.replace(/"/g, '\\"')}"` : text;
  };
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
  const HOST_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/i;
  function validSni(value) {
    const text = String(value || "").trim();
    return Boolean(text) && text.length <= 253 && HOST_RE.test(text);
  }
  function mtuValue() {
    const value = Number($("#mtu").value);
    if (!Number.isInteger(value) || value < 1200 || value > 1500) {
      throw new Error("MTU 必须是 1200-1500 之间的整数");
    }
    return value;
  }

  /* -------------------------------------------------------------- 本地记忆 --- */

  function flag(key) {
    try { return localStorage.getItem(key) === "1"; } catch { return false; }
  }
  function setFlag(key, on) {
    try {
      if (on) localStorage.setItem(key, "1");
      else localStorage.removeItem(key);
    } catch { /* 隐私模式忽略 */ }
  }
  function readStore(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch { return fallback; }
  }
  function writeStore(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* 忽略 */ }
  }

  /* -------------------------------------------------------------- 基础工具 --- */

  function toast(message) {
    const el = $("#toast");
    el.textContent = message;
    el.classList.add("show");
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => el.classList.remove("show"), 4500);
  }
  function status(message, error = false) {
    const el = $("#accountStatus");
    el.textContent = message;
    el.style.color = error ? "#fda4af" : "";
  }
  function fmtLocal(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { hour12: false });
  }
  function testUrl() {
    const el = $("#testUrl");
    return (el && el.value.trim()) || TEST_URL;
  }
  async function fetchText(path, timeout = 9000, extraTargets = []) {
    const targets = path.includes("://") ? [path, ...extraTargets] : [path, `${RAW_BASE}/${path}`, `${JSD_BASE}/${path}`, ...extraTargets];
    for (const target of targets) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeout);
      try {
        const glue = target.includes("?") ? "&" : "?";
        const res = await fetch(`${target}${glue}t=${Date.now()}`, { cache: "no-store", signal: controller.signal });
        if (!res.ok) continue;
        return await res.text();
      } catch { /* 换下一个来源 */ } finally {
        clearTimeout(timer);
      }
    }
    return null;
  }
  async function fetchJson(path, extraTargets = []) {
    const text = await fetchText(path, 9000, extraTargets);
    if (!text) return null;
    try { return JSON.parse(text); } catch { return null; }
  }

  /* ---------------------------------------------------------- 订阅地址 --- */

  function subPath() {
    return (state.subscription && state.subscription.path) || "";
  }
  function subUrl() { const path = subPath(); return path ? `${PAGES_BASE}/${path}` : ""; }
  function mirrorUrl() { const path = subPath(); return path ? `https://gh-proxy.com/${RAW_BASE}/${path}` : ""; }
  function importUrl() {
    const url = subUrl();
    return url ? `clash://install-config?url=${encodeURIComponent(url)}` : "";
  }
  function fillAddresses() {
    if (!subPath()) {
      blankAddresses();
      const remote = $("#subRemote");
      if (remote) remote.placeholder = "尚未发布订阅：运行 Actions 并勾选 commit";
      return;
    }
    $("#subRemote").value = subUrl();
    $("#subMirror").value = mirrorUrl();
    $("#clashImport").value = importUrl();
    ["#copyRemote", "#copyMirror", "#copyImport", "#qrButton"].forEach((id) => {
      if ($(id)) $(id).disabled = false;
    });
  }
  function blankAddresses() {
    ["#subRemote", "#subMirror", "#clashImport"].forEach((id) => {
      if ($(id)) $(id).value = "";
    });
    ["#copyRemote", "#copyMirror", "#copyImport", "#qrButton"].forEach((id) => {
      if ($(id)) $(id).disabled = true;
    });
  }
  function syncClearButton() {
    const button = $("#clearNow");
    if (!button) return;
    button.textContent = flag(LS_ACCOUNT) ? "恢复生成信息" : "一键清空生成信息";
  }
  function stopAutoClear() {
    clearTimeout(clearTimer);
    clearTimer = null;
    clearDeadline = 0;
    const el = $("#clearCountdown");
    if (el) el.textContent = "";
  }
  function clearGeneratedContent(manual = false) {
    stopAutoClear();
    state.account = null;
    state.canonicalYaml = "";
    state.manualOverride = false;
    state.outputs = { yaml: "", links: "" };
    $("#accountText").value = "";
    $("#result").hidden = true;
    $("#output").textContent = "";
    if (manual) {
      setFlag(LS_ACCOUNT, true);
      setFlag(LS_ADDR, true);
      blankAddresses();
      syncClearButton();
      status("已清空账号 JSON、输出与订阅地址，并记住该操作。点“恢复生成信息”可重新载入。");
    } else {
      status("页面敏感内容已自动清空（账号 JSON 与输出），订阅地址保留。");
    }
  }
  function isCleared() { return flag(LS_ACCOUNT); }
  function scheduleAutoClear() {
    stopAutoClear();
    clearDeadline = Date.now() + AUTO_CLEAR_MS;
    const tick = () => {
      const left = Math.max(0, clearDeadline - Date.now());
      const el = $("#clearCountdown");
      if (el) el.textContent = left > 0 ? `敏感内容 ${Math.ceil(left / 1000)}s 后自动清空` : "";
    };
    tick();
    clearTimer = setInterval(() => {
      if (Date.now() >= clearDeadline) clearGeneratedContent(false);
      else tick();
    }, 1000);
  }

  /* ---------------------------------------------------------- 端点池 --- */

  async function loadEndpoints() {
    const data = await fetchJson("configs/endpoints.json");
    if (data && Array.isArray(data.v4) && Array.isArray(data.ports)) {
      state.endpoints = Object.assign({}, FALLBACK_ENDPOINTS, data);
    }
  }
  function endpointServers(ep, mode, wantV6, h2Pool) {
    const v4 = h2Pool ? (ep.h2_v4 && ep.h2_v4.length ? ep.h2_v4 : ep.v4) : ep.v4;
    const v6 = h2Pool ? (ep.h2_v6 && ep.h2_v6.length ? ep.h2_v6 : ep.v6) : ep.v6;
    if (mode === "v6") return wantV6 ? [...v6] : [];
    if (mode === "v4") return [...v4];
    return [...v4, ...(wantV6 ? v6 : [])];
  }
  function historyFailures() {
    const totals = {};
    (state.healthHistory || []).slice(0, 5).forEach((entry) => {
      const fails = entry && entry.fails;
      if (!fails || typeof fails !== "object") return;
      Object.keys(fails).forEach((key) => {
        const count = Number(fails[key]);
        if (Number.isFinite(count) && count > 0) totals[key] = (totals[key] || 0) + count;
      });
    });
    return totals;
  }
  function selectNodes(list, count) {
    // 已知坏段已在 nodeList 里剔除，这里只负责排序与限量。
    const fails = historyFailures();
    const rank = ({ server, port }) => [
      (fails[`${server}:${port}`] || 0) >= 2 ? 1 : 0,
      server.includes(":") ? 1 : 0,
      server.includes(".198.") || server.includes(":103::") ? 0 : 1,
      Number(port) === 443 ? 0 : [500, 8443, 4500].includes(Number(port)) ? 1 : 2,
      server, Number(port),
    ];
    const compare = (a, b) => {
      const ra = rank(a), rb = rank(b);
      for (let i = 0; i < ra.length; i += 1) {
        if (ra[i] < rb[i]) return -1;
        if (ra[i] > rb[i]) return 1;
      }
      return 0;
    };
    const ordered = [...list].sort(compare);
    if (!count || count <= 0 || count >= ordered.length) return ordered;
    const buckets = new Map();
    ordered.forEach((node) => {
      if (!buckets.has(node.server)) buckets.set(node.server, []);
      buckets.get(node.server).push(node);
    });
    const keys = [...buckets.keys()].sort((a, b) => compare(buckets.get(a)[0], buckets.get(b)[0]));
    const picked = [];
    while (picked.length < count) {
      let added = false;
      for (const key of keys) {
        const bucket = buckets.get(key);
        if (!bucket.length) continue;
        picked.push(bucket.shift());
        added = true;
        if (picked.length >= count) break;
      }
      if (!added) break;
    }
    return picked;
  }
  function nodeList() {
    const ep = state.endpoints;
    const wantV6 = $("#ipv6").checked;
    const mode = $("#endpointMode").value;
    const portValue = $("#portMode").value;
    const h2Pool = $("#h2Pool") && $("#h2Pool").checked;
    const network = $("#network").value;
    const custom = ($("#customEndpoint").value || "").split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);

    const makePool = (net) => {
      const isH2 = net === "h2";
      const servers = endpointServers(ep, mode, wantV6, isH2 && h2Pool);
      custom.forEach((server) => {
        if (!servers.includes(server)) servers.push(server);
      });
      const useH2Ports = isH2;
      const allPorts = (useH2Ports ? (ep.h2_ports || FALLBACK_ENDPOINTS.h2_ports) : ep.ports).map(Number);
      const ports = portValue === "all" ? allPorts : [Number(portValue)];
      if (portValue !== "all" && !allPorts.includes(Number(portValue))) {
        throw new Error(`${net.toUpperCase()} 模式不支持端口 ${portValue}`);
      }
      return servers.flatMap((server) => ports.map((port) => ({ server, port, network: net })));
    };

    let list;
    if (network === "h2") {
      list = makePool("h2");
    } else if (network === "h3") {
      list = makePool("h3");
    } else {
      list = makePool("h3");
      const seen = new Set(list.map((n) => `${n.server}|${n.port}`));
      list.push(...makePool("h2").filter((n) => !seen.has(`${n.server}|${n.port}`)));
    }
    if (!list.length) throw new Error("请启用 IPv6 或更换 Endpoint 范围");
    // 已知坏段要在限量之前剔除，否则先按数量选完再过滤，会少发节点。
    const bad = state.endpoints.known_bad_segments || [];
    const usable = list.filter((n) => !bad.some((prefix) => n.server.startsWith(prefix)));
    if (!usable.length) throw new Error("没有可用节点：全部命中已知坏段（configs/endpoints.json）");
    return selectNodes(usable, Number($("#nodeCount").value || 0));
  }
  function healthOf(node) {
    const nodes = state.health && state.health.nodes;
    if (!Array.isArray(nodes)) return null;
    return nodes.find((n) => n.server === node.server && Number(n.port) === Number(node.port)
      && (!n.network || !node.network || n.network === node.network)) || null;
  }
  function orderedNodes() {
    const list = nodeList();
    if (!$("#sortByLatency").checked || !state.health || !Array.isArray(state.health.nodes)) return list;
    const tierOrder = { tunnel: 0, quic: 1, tls: 2, unverified: 3, quic_only: 4, tunnel_failed: 5, unreachable: 6 };
    return [...list].filter((n) => {
      const hit = healthOf(n);
      return !hit || hit.kept !== false;
    }).sort((a, b) => {
      const ha = healthOf(a), hb = healthOf(b);
      const ta = tierOrder[ha && ha.tier] ?? 7, tb = tierOrder[hb && hb.tier] ?? 7;
      if (ta !== tb) return ta - tb;
      const la = ha && ha.latencyMs, lb = hb && hb.latencyMs;
      if (la == null && lb == null) return 0;
      if (la == null) return 1;
      if (lb == null) return -1;
      return la - lb;
    });
  }
  function sniList() {
    const custom = ($("#sniPool").value || "").split(/[,，]+/).map((s) => s.trim()).filter(Boolean);
    const fallback = [$("#sni").value.trim() || "www.cloudflareaccess.com",
      ...(state.endpoints.sni_candidates || []).filter((s) => s !== $("#sni").value.trim())];
    const list = (custom.length ? custom : fallback).filter(validSni);
    if (!list.length) throw new Error("SNI 候选格式无效");
    return list;
  }
  function chainList() {
    return ($("#chainProxy").value || "").split(/[,，]+/).map((s) => s.trim()).filter(Boolean);
  }
  function chainEntries() {
    return chainList().map((raw, index) => {
      let url;
      try { url = new URL(raw); } catch { throw new Error(`二级代理地址无效：${raw}`); }
      const scheme = url.protocol.replace(":", "").toLowerCase();
      if (!["http", "https", "socks5", "socks5h"].includes(scheme)) {
        throw new Error(`二级代理只支持 http/https/socks5：${raw}`);
      }
      if (!url.hostname || !url.port) throw new Error(`二级代理缺少主机或端口：${raw}`);
      const entry = {
        name: `链式出口 ${index + 1}`,
        type: scheme.startsWith("socks5") ? "socks5" : "http",
        server: url.hostname.replace(/^\[|\]$/g, ""),
        port: Number(url.port),
      };
      if (scheme === "https") entry.tls = true;
      if (url.username) entry.username = decodeURIComponent(url.username);
      if (url.password) entry.password = decodeURIComponent(url.password);
      return entry;
    });
  }
  function chainBlock(entry) {
    const quote = (v) => `"${String(v).replace(/"/g, '\\"')}"`;
    let text = `  - name: ${quote(entry.name)}\n    type: ${entry.type}\n    server: ${q(entry.server)}\n    port: ${entry.port}`;
    if (entry.tls) text += "\n    tls: true";
    if (entry.username) text += `\n    username: ${quote(entry.username)}`;
    if (entry.password) text += `\n    password: ${quote(entry.password)}`;
    return text;
  }

  /* --------------------------------------------------------- 配置生成 --- */

  function frontHopCount() {
    const raw = $("#frontHop") ? Number($("#frontHop").value) : 0;
    return Number.isInteger(raw) && raw > 0 ? raw : 0;
  }
  function pickFronts(nodes) {
    const want = frontHopCount();
    if (!want) return [];
    if ($("#network").value === "h2") throw new Error("H2 模式没有 H3 入口，不能用前置跳");
    const fronts = [];
    const seen = new Set();
    nodes.forEach((node) => {
      if (fronts.length >= want) return;
      if ((node.network || "h3") !== "h3" || node.server.includes(":") || seen.has(node.server)) return;
      seen.add(node.server);
      fronts.push(`WARP | ${node.server} | ${node.port}`);
    });
    if (fronts.length < want) {
      throw new Error(`前置跳需要 ${want} 个不同的 H3 IPv4 入口，当前只有 ${fronts.length} 个`);
    }
    if (nodes.length <= fronts.length) throw new Error("前置跳数量必须小于发布节点数");
    return fronts;
  }
  function proxyBlock(name, node, sni, note, dialer) {
    const a = state.account;
    const ipv6Line = $("#ipv6").checked && a.ipv6 ? `\n    ipv6: ${a.ipv6}` : "";
    const dialerLine = dialer ? `\n    dialer-proxy: ${dialer}` : "";
    const networkLine = node.network === "h2" ? "\n    network: h2" : "";
    const mtu = mtuValue();
    return `  # ${note}\n  - name: "${name}"\n    type: masque\n    server: ${q(node.server)}\n    port: ${node.port}\n    private-key: ${a.privateKey}\n    public-key: ${pemBody(a.publicKey)}\n    ip: ${a.ipv4}${ipv6Line}\n    uri: https://cloudflareaccess.com\n    mtu: ${mtu}\n    udp: ${$("#udp").checked}\n    remote-dns-resolve: true\n    congestion-controller: ${$("#cc").value}\n    dns: [ 1.1.1.1, 8.8.8.8 ]\n    sni: ${q(sni)}${networkLine}${dialerLine}`;
  }
  function buildGroups(names, byServer, chainNames, frontNames) {
    const ind = (values, n = 6) => values.map((v) => `${" ".repeat(n)}- ${v}`).join("\n");
    const blocks = [];
    const entries = [];
    Object.keys(byServer).sort().forEach((server) => {
      const gname = `入口 ${server} 最快端口`;
      entries.push(gname);
      blocks.push(`  - name: ${q(gname)}\n    type: url-test\n    url: ${testUrl()}\n    interval: 300\n    tolerance: 50\n    timeout: 3000\n    lazy: true\n    proxies:\n${ind(byServer[server])}`);
    });
    const top = [
      ["🚀 节点选择", "select", ["♻️ 自动选择", "🔄 故障转移", "☑️ 手动切换", "DIRECT"], ""],
      ["♻️ 自动选择", "url-test", entries, `\n    url: ${testUrl()}\n    interval: 300\n    tolerance: 50\n    timeout: 3000\n    lazy: true`],
      ["☑️ 手动切换", "select", names, ""],
      ["🔄 故障转移", "fallback", names, `\n    url: ${testUrl()}\n    interval: 180\n    lazy: true`],
    ];
    if (chainNames.length) top.push(["链式出口", "select", chainNames, ""]);
    if (frontNames.length) {
      blocks.push(`  - name: ${q(FRONT_GROUP)}\n    type: url-test\n    url: ${testUrl()}\n    interval: 300\n    tolerance: 50\n    timeout: 3000\n    lazy: true\n    proxies:\n${ind(frontNames)}`);
    }
    const services = [
      ["🤖 AI服务", ["🚀 节点选择", "♻️ 自动选择", "DIRECT"]],
      ["📹 油管视频", ["🚀 节点选择", "♻️ 自动选择", "🔄 故障转移"]],
      ["🌍 国外媒体", ["🚀 节点选择", "♻️ 自动选择", "🎯 全球直连"]],
      ["📲 电报信息", ["🚀 节点选择", "♻️ 自动选择", "🎯 全球直连"]],
      ["Ⓜ️ 微软服务", ["🎯 全球直连", "🚀 节点选择", "♻️ 自动选择"]],
      ["🍎 苹果服务", ["🎯 全球直连", "🚀 节点选择", "♻️ 自动选择"]],
      ["🎯 全球直连", ["DIRECT", "🚀 节点选择", "♻️ 自动选择"]],
      ["🛑 全球拦截", ["REJECT", "DIRECT"]],
      ["🐟 漏网之鱼", ["🚀 节点选择", "🎯 全球直连"]],
    ];
    // 关闭分流规则时不再生成服务组，否则它们没有任何规则引用，校验会判为死组。
    const activeServices = $("#rules").checked
      ? services
      : services.filter(([name]) => ["🎯 全球直连", "🐟 漏网之鱼"].includes(name));
    [...top, ...activeServices.map(([name, proxies]) => [name, "select", proxies, ""])].forEach(([name, type, proxies, extra]) => {
      blocks.push(`  - name: ${q(name)}\n    type: ${type}${extra}\n    proxies:\n${ind(proxies)}`);
    });
    return blocks.join("\n");
  }
  function directDomains() {
    const values = ($("#directDomains").value || "").split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
    const seen = new Set();
    return values.map((value) => {
      let domain = value.toLowerCase();
      if (domain.startsWith("*.")) domain = domain.slice(2);
      if (domain.startsWith(".")) domain = domain.slice(1);
      const valid = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/.test(domain);
      if (!domain || domain.length > 253 || !valid) throw new Error(`自定义直连域名无效：${value}`);
      if (seen.has(domain)) return null;
      seen.add(domain);
      return domain;
    }).filter(Boolean);
  }
  function directCidrs() {
    const values = ($("#directCidrs").value || "").split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
    const seen = new Set();
    return values.map((value) => {
      const v4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?:\/(\d{1,2}))?$/.exec(value);
      if (v4) {
        const octets = v4.slice(1, 5).map(Number);
        const prefix = v4[5] ? Number(v4[5]) : 32;
        if (octets.some((n) => n > 255) || prefix > 32) throw new Error(`自定义直连 CIDR 无效：${value}`);
        const text = `${octets.join(".")}/${prefix}`;
        if (seen.has(text)) return null;
        seen.add(text);
        return text;
      }
      const v6 = /^([0-9a-f:]+)(?:\/(\d{1,3}))?$/i.exec(value);
      if (v6 && v6[1].includes(":")) {
        const prefix = v6[2] ? Number(v6[2]) : 128;
        if (prefix > 128) throw new Error(`自定义直连 CIDR 无效：${value}`);
        try { new URL(`http://[${v6[1]}]/`); } catch { throw new Error(`自定义直连 CIDR 无效：${value}`); }
        const text = `${v6[1].toLowerCase()}/${prefix}`;
        if (seen.has(text)) return null;
        seen.add(text);
        return text;
      }
      throw new Error(`自定义直连 CIDR 无效：${value}`);
    }).filter(Boolean);
  }
  function buildDnsPolicy() {
    if (!$("#rules").checked) return "";
    const domains = directDomains();
    if (!domains.length) return "";
    const lines = [];
    domains.forEach((domain) => {
      [domain, `+.${domain}`].forEach((key) => {
        lines.push(`    "${key}":\n      - https://223.5.5.5/dns-query\n      - https://1.12.12.12/dns-query`);
      });
    });
    return `${lines.join("\n")}\n`;
  }
  function buildRules() {
    if (!$("#rules").checked) return "\nrule-providers: {}\n\nrules:\n  - MATCH,🐟 漏网之鱼\n";
    const directDomainList = directDomains();
    const directCidrList = directCidrs();
    const base = "https://cdn.jsdelivr.net/gh/MetaCubeX/meta-rules-dat@meta/geo/geosite";
    const geoipBase = "https://cdn.jsdelivr.net/gh/MetaCubeX/meta-rules-dat@meta/geo/geoip";
    const acl = "https://cdn.jsdelivr.net/gh/ACL4SSR/ACL4SSR@master/Clash";
    const sets = ["private", "cn", "google", "youtube", "telegram", "github", "microsoft", "apple"];
    const providers = sets.map((n) => `  ${n}: {type: http, behavior: domain, format: mrs, url: "${base}/${n}.mrs", interval: 86400}`);
    [
      ["geoip_lan", "private"], ["geoip_cn", "cn"],
    ].forEach(([key, name]) => providers.push(`  ${key}: {type: http, behavior: ipcidr, format: mrs, url: "${geoipBase}/${name}.mrs", interval: 86400}`));
    [
      ["acl_ad", "BanAD.list"], ["acl_ai", "Ruleset/OpenAi.list"],
      ["acl_media", "ProxyMedia.list"], ["acl_lan", "LocalAreaNetwork.list"],
      ["acl_cn", "ChinaDomain.list"],
    ].forEach(([key, path]) => providers.push(`  ${key}: {type: http, behavior: domain, format: text, url: "${acl}/${path}", interval: 86400}`));
    const rules = [];
    directDomainList.forEach((domain) => rules.push(`  - DOMAIN-SUFFIX,${domain},🎯 全球直连`));
    directCidrList.forEach((cidr) => rules.push(`  - ${cidr.includes(":") ? "IP-CIDR6" : "IP-CIDR"},${cidr},🎯 全球直连,no-resolve`));
    rules.push(...AI_DOMAINS.map((d) => `  - DOMAIN-SUFFIX,${d},🤖 AI服务`));
    rules.push(
      "  - RULE-SET,acl_lan,🎯 全球直连", "  - RULE-SET,private,🎯 全球直连",
      "  - RULE-SET,cn,🎯 全球直连", "  - RULE-SET,acl_cn,🎯 全球直连",
      "  - RULE-SET,acl_ad,🛑 全球拦截", "  - RULE-SET,acl_ai,🤖 AI服务",
      "  - RULE-SET,youtube,📹 油管视频", "  - RULE-SET,telegram,📲 电报信息",
      "  - RULE-SET,github,🚀 节点选择", "  - RULE-SET,google,🚀 节点选择",
      "  - RULE-SET,microsoft,Ⓜ️ 微软服务", "  - RULE-SET,apple,🍎 苹果服务",
      "  - RULE-SET,acl_media,🌍 国外媒体",
      "  - RULE-SET,geoip_lan,🎯 全球直连", "  - RULE-SET,geoip_cn,🎯 全球直连",
      "  - MATCH,🐟 漏网之鱼",
    );
    return `\nrule-providers:\n${providers.join("\n")}\n\nrules:\n${rules.join("\n")}\n`;
  }
  function buildYaml() {
    const a = state.account;
    if (!a || !a.privateKey || !a.publicKey) throw new Error("当前账号缺少 MASQUE private_key 或 endpoint_pub_key，无法生成 Clash YAML");
    const nodes = orderedNodes();
    if (!nodes.length) throw new Error("没有可发布的节点");
    const names = namesOf(nodes);
    const snis = sniList();
    const chains = chainEntries();
    if (chains.length && frontHopCount()) throw new Error("前置跳与二级代理不能同时启用：每个节点只能有一个 dialer-proxy");
    const fronts = pickFronts(nodes);
    const frontSet = new Set(fronts);
    const byServer = {};
    names.forEach((name, i) => {
      const server = nodes[i].server;
      (byServer[server] || (byServer[server] = [])).push(name);
    });
    const blocks = nodes.map((node, i) => {
      const hit = healthOf(node);
      const note = hit && hit.publishedNote ? hit.publishedNote : "未测速";
      const dialer = chains.length ? "链式出口" : (frontSet.has(names[i]) ? "" : fronts.length ? FRONT_GROUP : "");
      return proxyBlock(names[i], node, snis[i % snis.length], note, dialer);
    });
    chains.forEach((entry) => blocks.push(chainBlock(entry)));
    const proxies = blocks.join("\n\n");
    if (!state.template) {
      throw new Error("模板未加载：请通过 http(s) 访问页面，或确认 configs/base-template.yaml 可读取");
    }
    return state.template
      .replace("__TIME__", new Date().toLocaleString("zh-CN"))
      .replace("__BIND__", "127.0.0.1")
      .replace(/__IPV6__/g, $("#ipv6").checked && a.ipv6 ? "true" : "false")
      .replace("__PROXIES__", proxies)
      .replace("__PROXY_GROUPS__", buildGroups(names, byServer, chains.map((entry) => entry.name), fronts))
      .replace("__RULES_BLOCK__", buildRules())
      .replace("__CUSTOM_DNS__", buildDnsPolicy());
  }
  function namesOf(nodes) {
    return nodes.map((n) => n.network === "h2"
      ? `WARP H2 | ${n.server} | ${n.port}`
      : `WARP | ${n.server} | ${n.port}`);
  }
  function buildLinks() {
    const a = state.account;
    if (!a || !a.privateKey || !a.publicKey) throw new Error("当前账号缺少 MASQUE 密钥，无法生成 masque:// 分享链接");
    const snis = sniList();
    const network = $("#network").value;
    const all = orderedNodes();
    // SNI 按节点在完整列表里的位置取，和 YAML 保持一致；不能按过滤后的 H3 子集重新编号。
    const indexOf = new Map(all.map((n, i) => [`${n.server}|${n.port}|${n.network || "h3"}`, i]));
    const nodes = network === "h3" ? all : all.filter((n) => n.network !== "h2");
    // masque:// 没有 network 参数；H2 与双轨模式只导出 H3 链接，避免把 H2 终点当 H3。
    if (!nodes.length) return "H2 模式仅提供 Mihomo YAML；masque:// 链接无法表达 network: h2。\n";
    const enc = (v) => encodeURIComponent(String(v)).replace(/%2C/g, ",");
    return nodes.map((n) => {
      const name = `WARP | ${n.server} | ${n.port}`;
      const index = indexOf.get(`${n.server}|${n.port}|${n.network || "h3"}`) ?? 0;
      const params = [
        `publicKey=${enc(pemBody(a.publicKey))}`,
        `privateKey=${enc(a.privateKey)}`,
        `ip=${enc(a.ipv4)}`,
        `dns=${enc("1.1.1.1, 8.8.8.8")}`,
        "udp=1", "cc=", "flag=CDN", `sni=${enc(snis[index % snis.length])}`,
      ].join("&");
      const host = n.server.includes(":") ? `[${n.server}]` : n.server;
      return `masque://${host}:${n.port}?${params}#${enc(name)}`;
    }).join("\n") + "\n";
  }
  function showTab(tab) {
    state.tab = tab;
    $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab));
    $("#output").textContent = state.outputs[tab] || "尚未生成，请先粘贴账号 JSON。";
    $("#copyOutput").disabled = !state.outputs[tab];
    $("#downloadOutput").disabled = !state.outputs[tab];
  }
  function render() {
    // 没有完整账号（缺 private_key 或 endpoint_pub_key）时不能生成任何有效产物，
    // 直接保持结果区隐藏；否则会渲染一段说明文字，还被当成可下载的 YAML。
    if (!state.account) {
      state.outputs.yaml = "";
      state.outputs.links = "";
      $("#result").hidden = true;
      return;
    }
    state.outputs.yaml = state.manualOverride || !state.canonicalYaml ? buildYaml() : state.canonicalYaml;
    state.outputs.links = buildLinks();
    $("#result").hidden = false;
    const mode = $("#network").value;
    const nodes = orderedNodes();
    const counts = nodes.reduce((acc, n) => {
      const key = n.network || "h3";
      acc[key] = (acc[key] || 0) + 1;
      return acc;
    }, {});
    const nodeLabel = mode === "both"
      ? `${nodes.length} 节点（H3 ${counts.h3 || 0} + H2 ${counts.h2 || 0}）`
      : `${nodes.length} 节点`;
    const hops = frontHopCount();
    $("#resultMeta").textContent = `${mode.toUpperCase()} · ${nodeLabel}${hops ? ` · 前置跳 ${hops}` : ""} · ${state.templateSource}`;
    showTab(state.tab);
    completeWizard("generate");
  }
  function parseAccount() {
    const raw = $("#accountText").value.trim();
    if (!raw) throw new Error("请先粘贴账号 JSON，或使用 Actions 生成的公开订阅");
    const root = JSON.parse(raw);
    const account = root && root.success && root.content ? root.content : root;
    const privateKey = account.private_key || account.privateKey || "";
    const publicKey = account.endpoint_pub_key || account.public_key || "";
    const ipv4 = account.ipv4 || account.address || "";
    const ipv6 = account.ipv6 || "";
    if (!privateKey) throw new Error("账号缺少 private_key");
    if (!publicKey) throw new Error("账号缺少 endpoint_pub_key");
    if (!ipv4) throw new Error("账号缺少 ipv4");
    state.account = { privateKey, publicKey, ipv4, ipv6, raw: $("#accountText").value.trim() };
  }
  async function copyText(text, message = "已复制") {
    try {
      await navigator.clipboard.writeText(text);
      toast(message);
    } catch {
      const area = document.createElement("textarea");
      area.value = text;
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
      toast(message);
    }
  }

  /* --------------------------------------------------------------- 状态栏 --- */

  function renderMeta() {
    const meta = state.meta;
    if (!meta) {
      $("#statLast").textContent = "未读取到 meta.json";
      $("#statNodes").textContent = "运行一次 Actions 后可见";
      $("#statBest").textContent = "—";
      return;
    }
    $("#statLast").textContent = fmtLocal(meta.generatedAt) || meta.generatedAtLocal || "—";
    const verified = meta.probed ? String(meta.verified ?? 0) : "未测速";
    $("#statNodes").textContent = `${meta.nodes ?? "—"} / ${verified}`;
    const best = meta.bestEndpoint && meta.bestEndpoint.latencyMs;
    $("#statBest").textContent = best != null ? `${best} ms · :${meta.bestEndpoint.port}` : "—";
  }
  async function loadMeta() {
    renderMeta();
    const meta = await fetchJson("configs/meta.json");
    if (meta && typeof meta === "object") state.meta = meta;
    renderMeta();
  }

  /* --------------------------------------------------------------- 健康度 --- */

  function renderHealth() {
    const health = state.health;
    const table = $("#healthTable");
    const hints = $("#healthHints");
    if (!health) {
      table.innerHTML = "";
      hints.innerHTML = '<p class="hint">尚未读取到 <code>configs/health.json</code>，运行一次 Actions 后会生成。</p>';
      return;
    }
    if (health.skipped) {
      table.innerHTML = "";
      hints.innerHTML = '<p class="hint">最近一次生成跳过了测速，节点按默认顺序发布。</p>';
      return;
    }
    const verified = health.verified ?? 0;
    const rows = (health.nodes || []).map((n) => {
      const tier = n.tier || (n.verified ? "quic" : "unreachable");
      const label = { tunnel: "隧道已验证", quic: "QUIC 已验证", tls: "TLS 可达", unverified: "未验证", quic_only: "仅回包", tunnel_failed: "握手失败", unreachable: "不可达" }[tier] || tier;
      const cls = n.kept === false ? "fail" : tier === "tunnel" ? "ok" : "warn";
      const detail = n.error ? `<span class="err">${esc(n.error)}</span>` : esc(n.reason || "—");
      return `<tr><td><code>${esc(n.server)}</code></td><td>${esc(n.port)}</td><td><span class="badge ${cls}">${label}</span></td><td>${n.latencyMs != null ? n.latencyMs + " ms" : "—"}</td><td>${esc(n.method || "—")}</td><td>${detail}</td></tr>`;
    }).join("");
    const tiers = health.tiers || {};
    const coloCounts = (health.observedColo || {}).counts || {};
    const coloText = Object.keys(coloCounts).length
      ? " · Runner 落地 " + Object.entries(coloCounts).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k}×${v}`).join(" / ")
      : "";
    table.innerHTML = `
      <div class="table-head"><b>端点探测</b><span>${fmtLocal(health.checkedAt)} · 已验证 ${verified}/${health.total} · 隧道 ${tiers.tunnel || 0} · 仅回包 ${tiers.quic_only || 0} · 剔除 ${health.dropped} · 阈值 ${health.maxLatency}ms${coloText}</span></div>
      <table class="data-table"><thead><tr><th>端点</th><th>端口</th><th>结果</th><th>延迟</th><th>方式</th><th>错误</th></tr></thead><tbody>${rows}</tbody></table>`;
    const hintList = (health.hints || []).map((h) => `<li>${esc(h)}</li>`).join("");
    hints.innerHTML = hintList ? `<div class="hint-block-in"><b>排查提示</b><ul>${hintList}</ul></div>` : "";
    renderTrend();
  }
  function renderTrend() {
    const box = $("#healthTrend");
    if (!box) return;
    const history = state.healthHistory || [];
    if (history.length < 2) {
      box.innerHTML = '<p class="hint">运行两次以上后显示可用率趋势。</p>';
      return;
    }
    const rows = history.slice(0, 10).reverse().map((h) => {
      const pct = h.total ? Math.round((h.verified / h.total) * 100) : 0;
      return `<div class="trend-row"><span>${fmtLocal(h.checkedAt)}</span><div class="trend-bar"><i style="width:${pct}%"></i></div><b>${pct}%</b></div>`;
    }).join("");
    box.innerHTML = `<div class="table-head"><b>最近 ${Math.min(10, history.length)} 次探测趋势</b><span>绿色为已验证比例</span></div>${rows}`;
  }
  function checkRow(kind, title, detail) {
    const icon = kind === "ok" ? "✓" : kind === "warn" ? "!" : "×";
    return `<div class="check-row ${kind}"><span class="dot">${icon}</span><div><b>${esc(title)}</b><p>${esc(detail)}</p></div></div>`;
  }
  async function runCheck() {
    const box = $("#checkResult");
    $("#checkMeta").textContent = "检测中…";
    box.innerHTML = checkRow("warn", "正在检测…", "订阅文件、账号文件、测速报告、本机直连");
    const rows = [];
    const hints = [];
    const begun = performance.now();
    const yaml = subPath() ? await fetchText(subPath(), 8000) : "";
    const cost = Math.round(performance.now() - begun);
    if (yaml) {
      const nodes = (yaml.match(/type:\s*masque/g) || []).length;
      rows.push(checkRow("ok", "订阅文件可访问", `${subUrl()} · ${cost}ms · ${nodes} 个 masque 节点`));
      completeWizard("subscribe");
    } else if (!subPath()) {
      rows.push(checkRow("fail", "尚未发布订阅", "没有读到 configs/subscription.json：运行 Actions 并勾选 commit，或在下方本地生成。"));
      hints.push("订阅地址含随机 token；发布后以 configs/subscription.json 里的 path 为准。");
    } else {
      rows.push(checkRow("fail", "订阅文件读取失败", `${subUrl()} 不可读，确认 Actions 勾选了 commit，或仓库设为私有后改用本地生成。`));
      hints.push("订阅地址含随机 token；以 configs/subscription.json 里的 path 为准。");
    }
    if (isCleared()) {
      rows.push(checkRow("warn", "账号文件已按你的操作跳过", "你点过“一键清空”。点“恢复生成信息”可重新载入。"));
    } else {
      const account = await fetchJson("configs/usque-config.json");
      rows.push(account
        ? checkRow("ok", "账号文件已发布", "已读取 configs/usque-config.json（含私钥，注意仓库可见性）。")
        : checkRow("warn", "账号文件未公开", "仓库里没有可读取的 configs/usque-config.json。"));
    }
    const health = state.health;
    if (health && !health.skipped) {
      const verified = health.verified ?? 0;
      rows.push(checkRow(verified > 0 ? "ok" : "fail", `端点探测 ${verified}/${health.total} 已验证`,
        `隧道 ${(health.tiers || {}).tunnel || 0} · ${fmtLocal(health.checkedAt)}`));
      (health.hints || []).forEach((h) => hints.push(h));
    } else {
      rows.push(checkRow("warn", "没有测速报告", "configs/health.json 缺失或本次生成跳过了测速。"));
    }
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 8000);
      try {
        await fetch(`${TEST_URL}?t=${Date.now()}`, { mode: "no-cors", cache: "no-store", signal: controller.signal });
        rows.push(checkRow("ok", "本机可直连 Cloudflare", `已向 ${TEST_URL} 发起请求。`));
      } finally {
        clearTimeout(timer);
      }
    } catch {
      rows.push(checkRow("fail", "本机直连 Cloudflare 失败", "请检查本机网络、DNS 或系统代理。"));
    }
    rows.push(checkRow("warn", "内核要求", KERNEL_HINT));
    box.innerHTML = rows.join("");
    $("#checkMeta").textContent = `上次自检：${new Date().toLocaleTimeString("zh-CN", { hour12: false })}`;
    if (hints.length) $("#healthHints").innerHTML = `<div class="hint-block-in"><b>排查提示</b><ul>${hints.map((h) => `<li>${esc(h)}</li>`).join("")}</ul></div>`;
    completeWizard("check");
  }

  async function checkColo() {
    const out = $("#coloResult");
    if (!out) return;
    out.textContent = "检测中…";
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(`${TEST_URL}?t=${Date.now()}`, { cache: "no-store", signal: controller.signal });
      const text = await res.text();
      const trace = {};
      text.split("\n").forEach((line) => {
        const at = line.indexOf("=");
        if (at > 0) trace[line.slice(0, at).trim()] = line.slice(at + 1).trim();
      });
      if (!trace.colo) throw new Error("trace 未返回 colo");
      const via = trace.warp === "on" || trace.warp === "plus" ? "已走 WARP" : "未走 WARP（当前是直连出口）";
      out.textContent = `${via} · 落地 ${trace.colo} · 出口 ${trace.ip || "—"}`;
      out.title = `colo=${trace.colo} loc=${trace.loc || "—"} warp=${trace.warp || "—"}`;
    } catch {
      out.innerHTML = '读取失败（浏览器跨域或网络不可达）。<a href="https://cloudflare.com/cdn-cgi/trace" target="_blank" rel="noopener">新标签打开 trace</a> 手动查看 colo。';
    } finally {
      clearTimeout(timer);
    }
  }

  /* ------------------------------------------------------------- 账户库 --- */

  function renderLibrary() {
    const select = $("#accountLibrary");
    if (!select) return;
    const storedLibrary = readStore(LS_LIBRARY, []);
    const library = Array.isArray(storedLibrary) ? storedLibrary : [];
    const selected = readStore(LS_LIBRARY_SELECTED, "");
    select.innerHTML = '<option value="">— 选择已保存的账号 —</option>' + library.map((item, i) =>
      `<option value="${i}"${String(i) === String(selected) ? " selected" : ""}>${esc(item.name || `账号 ${i + 1}`)}</option>`).join("");
    const active = library[Number(selected)];
    if (active && $("#accountText") && !$("#accountText").value.trim()) {
      $("#accountText").value = active.json;
      try { parseAccount(); } catch { /* 忽略 */ }
    }
  }
  function saveAccount() {
    const raw = $("#accountText").value.trim();
    if (!raw) { toast("请先粘贴账号 JSON"); return; }
    let account;
    try {
      const root = JSON.parse(raw);
      account = root && root.success && root.content ? root.content : root;
    } catch { toast("账号 JSON 格式错误"); return; }
    // 存进账户库的东西必须能直接生成订阅，否则下次选中只会得到一条报错。
    const usable = account && (account.private_key || account.privateKey)
      && (account.endpoint_pub_key || account.public_key) && (account.ipv4 || account.address);
    if (!usable) { toast("账号缺少 private_key / endpoint_pub_key / ipv4，未保存"); return; }
    const storedLibrary = readStore(LS_LIBRARY, []);
    const library = Array.isArray(storedLibrary) ? storedLibrary : [];
    const name = ($("#accountName").value || "").trim() || `账号 ${library.length + 1}`;
    library.push({ name, json: raw, savedAt: new Date().toISOString() });
    writeStore(LS_LIBRARY, library);
    writeStore(LS_LIBRARY_SELECTED, library.length - 1);
    renderLibrary();
    toast("已保存到本机浏览器账户库（含私钥，不会上传）");
  }
  function deleteAccount() {
    const select = $("#accountLibrary");
    const index = Number(select.value);
    if (!select.value) { toast("请先选择账号"); return; }
    const storedLibrary = readStore(LS_LIBRARY, []);
    const library = Array.isArray(storedLibrary) ? storedLibrary : [];
    library.splice(index, 1);
    writeStore(LS_LIBRARY, library);
    writeStore(LS_LIBRARY_SELECTED, "");
    renderLibrary();
    toast("已从本机账户库删除");
  }

  /* ------------------------------------------------------------- 向导/版本 --- */

  function renderWizard() {
    const saved = readStore(LS_WIZARD, state.wizard);
    state.wizard = saved && typeof saved === "object" ? { ...state.wizard, ...saved } : state.wizard;
    ["generate", "subscribe", "check"].forEach((step) => {
      const el = $(`#step-${step}`);
      if (el) el.classList.toggle("done", !!state.wizard[step]);
    });
  }
  function completeWizard(step) {
    state.wizard[step] = true;
    writeStore(LS_WIZARD, state.wizard);
    renderWizard();
  }
  function exportDiagnostic() {
    const meta = state.meta ? { ...state.meta } : null;
    if (meta) {
      delete meta.token;
      delete meta.subscriptionPath;
    }
    const payload = {
      generatedAt: new Date().toISOString(), templateSource: state.templateSource,
      endpoints: state.endpoints, meta,
      health: state.health ? { tiers: state.health.tiers, verified: state.health.verified,
        total: state.health.total, dropped: state.health.dropped } : null,
      options: { network: $("#network").value, count: $("#nodeCount").value,
        h2Pool: $("#h2Pool").checked, frontHop: frontHopCount(), mtu: $("#mtu").value,
        sniPool: $("#sniPool").value, chainProxy: !!chainList().length },
      note: "此报告不含私钥、账号 JSON 或订阅 token",
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "warp-masque-diagnostic.json";
    a.click();
    URL.revokeObjectURL(url);
    toast("已导出脱敏诊断报告");
  }
  function showQr() {
    const text = subUrl();
    if (!text) { toast("没有可展示的订阅地址"); return; }
    if (typeof window.qrcode !== "function") { toast("二维码组件未加载，请刷新页面重试"); return; }
    let svg;
    try {
      const qr = window.qrcode(0, "M");
      qr.addData(text);
      qr.make();
      // 用内联 SVG 而不是 <img src="data:image/gif;...">，避免部分浏览器拦截 GIF data URL
      svg = qr.createSvgTag({ cellSize: 6, margin: 4 });
    } catch {
      toast("二维码生成失败，请改用复制订阅地址");
      return;
    }
    $("#qrImage").innerHTML = svg;
    $("#qrUrl").textContent = text;
    $("#qrModal").hidden = false;
    $("#qrClose").focus();
  }
  function closeQr() {
    const modal = $("#qrModal");
    if (!modal || modal.hidden) return;
    modal.hidden = true;
    $("#qrImage").innerHTML = "";
  }

  /* --------------------------------------------------------------- 事件 --- */

  function bindEvents() {
    $("#generate").addEventListener("click", () => {
      try {
        parseAccount();
        state.manualOverride = true;
        render();
        status("已从账号 JSON 本地生成配置；页面敏感内容将在 60 秒后自动清空。");
        scheduleAutoClear();
        toast("配置已生成");
      } catch (error) { toast(error.message); }
    });
    $("#clearNow").addEventListener("click", () => {
      if (flag(LS_ACCOUNT)) {
        setFlag(LS_ACCOUNT, false);
        setFlag(LS_ADDR, false);
        fillAddresses();
        syncClearButton();
        loadPublishedConfig(true);
        return;
      }
      clearGeneratedContent(true);
      toast("已清空并记住，下次打开保持空白");
    });
    $("#copyRemote").addEventListener("click", () => { copyText(subUrl(), "订阅地址已复制"); completeWizard("subscribe"); });
    $("#copyMirror").addEventListener("click", () => copyText(mirrorUrl(), "镜像地址已复制"));
    $("#copyImport").addEventListener("click", () => copyText(importUrl(), "导入链接已复制"));
    if ($("#qrButton")) $("#qrButton").addEventListener("click", showQr);
    if ($("#qrClose")) $("#qrClose").addEventListener("click", closeQr);
    if ($("#qrModal")) $("#qrModal").addEventListener("click", (e) => { if (e.target.id === "qrModal") closeQr(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeQr(); });
    $("#copyOutput").addEventListener("click", async () => {
      if (/private-key|privateKey/.test(state.outputs[state.tab]) && !confirm("输出中含私钥，等同账号凭据。确认复制？")) return;
      await copyText(state.outputs[state.tab] || "");
    });
    $("#downloadOutput").addEventListener("click", () => {
      const ext = { yaml: "yaml", links: "txt" }[state.tab];
      const text = state.outputs[state.tab];
      if (!text || !ext) return;
      if (!confirm("下载内容含私钥，等同账号凭据。确认下载？")) return;
      const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `warp-masque.${ext}`;
      a.click();
      URL.revokeObjectURL(url);
    });
    $$(".tab").forEach((tab) => tab.addEventListener("click", () => showTab(tab.dataset.tab)));
    // 改动选项后，本地输出应以当前选项重新渲染，而不是继续显示已发布的 YAML
    $$("#network, #endpointMode, #portMode, #nodeCount, #frontHop, #sni, #sniPool, #mtu, #chainProxy, #directDomains, #directCidrs, #customEndpoint, #cc, #testUrl, #ipv6, #h2Pool, #udp, #rules, #sortByLatency")
      .forEach((el) => el.addEventListener("change", () => {
        if ($("#result").hidden) return;
        const previous = state.manualOverride;
        try {
          state.manualOverride = true;
          render();
        } catch (error) {
          // 选项组合非法（例如 H2 选了 H3 专属端口）时保留上一份输出并提示，
          // 不能让异常冒到控制台后只剩一份过期的 YAML。
          state.manualOverride = previous;
          toast(error.message || "当前选项组合无法生成配置");
        }
      }));
    $("#runCheck").addEventListener("click", runCheck);
    if ($("#coloCheck")) $("#coloCheck").addEventListener("click", checkColo);
    $("#loadDemo").addEventListener("click", () => {
      $("#accountText").value = JSON.stringify({
        private_key: "MHcCAQEEI" + "A".repeat(120),
        endpoint_pub_key: "-----BEGIN PUBLIC KEY-----\nMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE" + "A".repeat(64) + "\n-----END PUBLIC KEY-----",
        ipv4: "172.16.0.2", ipv6: "2606:4700:110::1", note: "示例结构，仅用于预览，不能连接",
      }, null, 2);
      status("已填入示例结构（仅预览，不能连接）。");
    });
    if ($("#saveAccount")) $("#saveAccount").addEventListener("click", saveAccount);
    if ($("#deleteAccount")) $("#deleteAccount").addEventListener("click", deleteAccount);
    if ($("#accountLibrary")) $("#accountLibrary").addEventListener("change", (e) => {
      writeStore(LS_LIBRARY_SELECTED, e.target.value);
      renderLibrary();
    });
    if ($("#diagnosticExport")) $("#diagnosticExport").addEventListener("click", exportDiagnostic);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && clearDeadline && Date.now() >= clearDeadline) clearGeneratedContent(false);
    });
  }

  /* ------------------------------------------------------------- 载入已发布 --- */

  async function loadPublishedConfig(announce = false) {
    if (isCleared()) {
      status("已按上次“一键清空”保持空白。点“恢复生成信息”可重新载入。");
      return;
    }
    status("正在读取已发布的配置…");
    let yaml = null;
    const sub = await fetchJson("configs/subscription.json");
    if (sub && sub.path && /^configs\/sub-[a-f0-9]{32}\.yaml$/.test(sub.path)) {
      state.subscription = sub;
    } else {
      state.subscription = null;
    }
    const account = await fetchJson("configs/usque-config.json");
    yaml = subPath() ? await fetchText(subPath()) : "";
    if (!account && !yaml) {
      status("未找到已发布的配置。请运行 Actions（开启 commit）或手动粘贴账号。", true);
      fillAddresses();
      return;
    }
    if (account) {
      $("#accountText").value = JSON.stringify(account, null, 2);
      try { parseAccount(); } catch { /* 订阅仍可展示 */ }
    }
    if (yaml) {
      state.canonicalYaml = yaml;
      state.manualOverride = false;
    }
    fillAddresses();
    render();
    status(`${announce ? "已恢复并重新载入" : "已自动载入"} Actions 发布的配置；敏感内容将在 60 秒后自动清空。`);
    scheduleAutoClear();
  }
  async function loadHealth() {
    const health = await fetchJson("configs/health.json");
    if (health && typeof health === "object") {
      state.health = health;
      renderHealth();
    }
    const history = await fetchJson("configs/health-history.json");
    if (Array.isArray(history)) {
      state.healthHistory = history;
      renderTrend();
    }
  }

  /* ------------------------------------------------------------------ 启动 --- */

  function init() {
    if (started) return;
    started = true;
    $("#repoLink").href = REPO_URL;
    $("#actionsLink").href = ACTIONS_URL;
    if (flag(LS_ADDR)) blankAddresses();
    else fillAddresses();
    bindEvents();
    syncClearButton();
    renderWizard();
    renderLibrary();
    (async () => {
      try {
        await loadEndpoints();
        state.template = await fetchText("configs/base-template.yaml");
        if (!state.template) throw new Error("模板 configs/base-template.yaml 加载失败");
        state.templateSource = "configs/base-template.yaml";
        loadMeta();
        await loadHealth();
        await loadPublishedConfig();
      } catch (error) {
        status("初始化未完成：" + (error && error.message ? error.message : error) + "；可刷新重试，或直接粘贴账号 JSON。", true);
      }
    })();
    setInterval(() => { loadMeta(); loadHealth(); }, 10 * 60_000);
  }

  if (document.readyState === "loading") {
    window.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})();
