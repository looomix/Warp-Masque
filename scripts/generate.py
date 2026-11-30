#!/usr/bin/env python3
"""把 usque 的 config.json 转换成 WARP / MASQUE 订阅与多客户端输出。

Usage:
    python3 scripts/generate.py <config.json> <outdir> [options]

输出（位于 <outdir>）:
    warp-masque.yaml             Mihomo / Clash.Meta MASQUE 订阅
    warp-masque.sing-box.json    sing-box 原生配置（另存 sub-<token>.sing-box.json）
    warp-masque-links.txt        masque:// 分享链接
    health.json / health-history.json  端点探测报告与历史
    meta.json                    生成时间 / 统计 / 订阅路径
    subscription.json            订阅 token 与路径（用于轮换）

设计要点:
  - 端点池只从 configs/endpoints.json 读取，不再在代码里维护第二份。
  - 探测分三级：tunnel（真实握手）/ quic（版本协商回包）/ tls（仅 TCP+TLS）。
  - 订阅路径带随机 token，轮换后立即作废旧路径。
"""
import argparse
import json
import os
import random
import re
import socket
import ssl
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_ENDPOINTS = os.path.join(ROOT, "configs", "endpoints.json")
DEFAULT_TEMPLATE = os.path.join(ROOT, "configs", "base-template.yaml")

# 读取失败时的兜底常量（与 configs/endpoints.json 保持一致）
FALLBACK = {
    "v4": ["162.159.198.1", "162.159.198.2", "162.159.199.1", "162.159.199.2"],
    "v6": ["2606:4700:103::1", "2606:4700:103::2", "2606:4700:104::1", "2606:4700:104::2"],
    "ports": [443, 500, 1701, 4500, 4443, 8443, 8095],
    "h2_v4": [], "h2_v6": [], "h2_ports": [443, 8443, 2053, 2096, 2087, 2083],
    "known_bad_segments": ["162.159.194", "162.159.196", "162.159.197", "162.159.204",
                           "2606:4700:102", "2606:4700:105"],
    "sni_candidates": ["www.cloudflareaccess.com", "speed.cloudflare.com",
                       "zt-masque.cloudflareclient.com"],
}
TEST_URL = "https://cloudflare.com/cdn-cgi/trace"
BEIJING = timezone(timedelta(hours=8))
QUIC_PROBE_VERSION = b"\x00\x00\x00\x02"
SNI = "www.cloudflareaccess.com"
KERNEL_HINT = "MASQUE 出站需要 Mihomo Alpha 内核（>= 1.19.0-alpha）；稳定版会报 unknown proxy type"
NO_ROUTE_CODES = {101, 113, 51, 65, 10051, 10065}
MRS_BASE = "https://cdn.jsdelivr.net/gh/MetaCubeX/meta-rules-dat@meta/geo/geosite"
ACL_BASE = "https://cdn.jsdelivr.net/gh/ACL4SSR/ACL4SSR@master/Clash"
AI_DOMAINS = [
    "chatgpt.com", "openai.com", "oaistatic.com", "oaiusercontent.com",
    "anthropic.com", "claude.ai", "claudeusercontent.com",
    "gemini.google.com", "aistudio.google.com", "generativelanguage.googleapis.com",
    "notebooklm.google.com", "x.ai", "grok.com", "perplexity.ai", "mistral.ai",
    "cohere.ai", "groq.com", "openrouter.ai", "cursor.com", "windsurf.com",
    "deepseek.com", "kimi.com", "zhipuai.cn", "dashscope.aliyuncs.com",
    "huggingface.co", "replicate.com",
]


# ------------------------------------------------------------------ utils ---

def local_stamp():
    return datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S")


def utc_stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pem_body(value):
    return "".join(
        line.strip() for line in str(value or "").splitlines()
        if line.strip() and not line.startswith("-----")
    )


def q(value):
    """需要时给 YAML 标量加引号（裸 IPv6 必须加引号）。"""
    value = str(value)
    return '"%s"' % value.replace('"', '\\"') if (":" in value or " " in value) else value


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def read_text(path, default=""):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return default


def load_config(path):
    data = read_json(path)
    if not isinstance(data, dict):
        raise SystemExit("无法解析账号配置: " + path)
    root = data.get("content") if data.get("success") and data.get("content") else data
    missing = [key for key in ("private_key", "endpoint_pub_key", "ipv4") if not root.get(key)]
    if missing:
        raise SystemExit("config.json 缺少字段: " + ", ".join(missing))
    return root


def load_endpoints(path):
    data = read_json(path, {}) or {}
    if not isinstance(data, dict):
        data = {}
    merged = dict(FALLBACK)
    for key, value in data.items():
        if key in merged and isinstance(value, list) and value:
            merged[key] = value
    return merged


def family(server):
    return "v6" if ":" in server else "v4"


def net_error(exc):
    code = getattr(exc, "errno", None) or getattr(exc, "winerror", None)
    if code in NO_ROUTE_CODES:
        return "unroutable"
    return (str(exc)[:60] or type(exc).__name__)


def host_has_ipv6(ep):
    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    try:
        sock.connect((ep["v6"][0], 443))
        return True
    except OSError:
        return False
    finally:
        sock.close()


# --------------------------------------------------------- candidate pool ---

def build_candidates(ep, transport="h3", h2_pool=False, custom=None,
                     include_v6=True, count=0):
    if transport == "h2" and h2_pool:
        v4 = list(ep.get("h2_v4") or ep["v4"])
        v6 = list(ep.get("h2_v6") or ep["v6"])
        ports = list(ep.get("h2_ports") or FALLBACK["h2_ports"])
    else:
        v4, v6, ports = list(ep["v4"]), list(ep["v6"]), list(ep["ports"])
    servers = list(v4) + (list(v6) if include_v6 else [])
    for extra in (custom or []):
        extra = str(extra).strip()
        if extra and extra not in servers:
            servers.append(extra)
    candidates = [(s, p) for s in servers for p in ports]
    return select_candidates(candidates, count, ep)


def select_candidates(candidates, count, ep):
    """已知可用入口优先 + 入口轮转分散，不复制组合凑数。"""
    if not count or count <= 0 or count >= len(candidates):
        return candidates
    bad_prefixes = tuple(ep.get("known_bad_segments") or [])

    def rank(pair):
        server, port = pair
        bad = 1 if server.startswith(bad_prefixes) else 0
        v6 = 1 if family(server) == "v6" else 0
        port_rank = 0 if port == 443 else 1 if port in (500, 8443, 4500) else 2
        preferred = 0 if ".198." in server or ":103::" in server else 1
        return (bad, v6, preferred, port_rank, server, port)

    ordered = sorted(candidates, key=rank)
    buckets = {}
    for pair in ordered:
        buckets.setdefault(pair[0], []).append(pair)
    round_robin = []
    keys = sorted(buckets)
    while len(round_robin) < len(candidates):
        added = False
        for key in keys:
            if buckets[key]:
                round_robin.append(buckets[key].pop(0))
                added = True
                if len(round_robin) >= count:
                    break
        if not added:
            break
    selected = round_robin[:count]
    # 轮转后把已知最优组合补回前面
    head = [p for p in ordered if p in selected]
    for pair in ordered:
        if len(head) >= count:
            break
        if pair not in head:
            head.append(pair)
    return head[:count]


# ---------------------------------------------------------------- probing ---

def probe_quic(server, port, timeout, attempts=4):
    dcid, scid = os.urandom(8), os.urandom(8)
    packet = b"\xc0" + QUIC_PROBE_VERSION + bytes([len(dcid)]) + dcid
    packet += bytes([len(scid)]) + scid
    packet += b"\x00" * (1200 - len(packet))
    sock_family = socket.AF_INET6 if family(server) == "v6" else socket.AF_INET
    best, last, hits = None, "quic 无响应", 0
    for _ in range(max(1, attempts)):
        sock = socket.socket(sock_family, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        started = time.perf_counter()
        try:
            sock.sendto(packet, (server, port))
            sock.recvfrom(2048)
            latency = round((time.perf_counter() - started) * 1000)
            best = latency if best is None else min(best, latency)
            hits += 1
            if hits >= 2:
                break
        except socket.timeout:
            last = "quic 无响应"
        except OSError as exc:
            last = net_error(exc)
        finally:
            sock.close()
    return best, last


def probe_tls(server, port, timeout, sni):
    sock = None
    started = time.perf_counter()
    try:
        sock = socket.create_connection((server, port), timeout=timeout)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        sock = ctx.wrap_socket(sock, server_hostname=sni)
        return round((time.perf_counter() - started) * 1000), None
    except Exception as exc:
        return None, net_error(exc)
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def probe(server, port, timeout, sni=SNI):
    base = {"server": server, "port": port, "family": family(server)}
    latency, error = probe_quic(server, port, timeout)
    if latency is not None:
        return dict(base, ok=True, latencyMs=latency, method="quic",
                    tier="quic", error=None, unroutable=False)
    unroutable = error == "unroutable"
    if port in (443, 8443) and not unroutable:
        tls_latency, tls_error = probe_tls(server, port, timeout, sni)
        if tls_latency is not None:
            return dict(base, ok=True, latencyMs=tls_latency, method="tls",
                        tier="tls", error=None, unroutable=False)
        error = "quic: %s / tls: %s" % (error, tls_error)
    return dict(base, ok=False, latencyMs=None,
                method="quic+tls" if port in (443, 8443) else "quic",
                tier="unreachable", error=error, unroutable=unroutable)


def probe_all(nodes, timeout, workers=8):
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(nodes)))) as pool:
        return list(pool.map(lambda n: probe(n[0], n[1], timeout), nodes))


def classify(results, max_latency, has_ipv6, ep, keep_known_bad=False):
    """tier: tunnel > quic > tls > quic_only > unreachable。"""
    bad_prefixes = tuple(ep.get("known_bad_segments") or [])
    v6_fail = [r for r in results if r["family"] == "v6" and not r["ok"]]
    v6_unroutable = not has_ipv6 or (bool(v6_fail) and all(r["unroutable"] for r in v6_fail))
    nodes = []
    for result in results:
        item = dict(result)
        known_bad = bool(bad_prefixes) and result["server"].startswith(bad_prefixes)
        item["knownBad"] = known_bad
        item["verified"] = bool(result["ok"])
        if known_bad and not keep_known_bad:
            item["kept"] = False
            item["reason"] = "已知回包但隧道握手失败段（endpoints.json）"
            item["tier"] = "quic_only"
        elif result["ok"]:
            item["kept"] = (result["latencyMs"] or 10 ** 9) <= max_latency
            item["reason"] = None if item["kept"] else "延迟超阈值"
        elif result["family"] == "v6" and v6_unroutable:
            item["kept"] = True
            item["reason"] = "Runner 无 IPv6 出口"
        else:
            item["kept"] = False
            item["reason"] = "探测无响应"
        nodes.append(item)
    order = {"tunnel": 0, "quic": 1, "tls": 2, "quic_only": 3, "unreachable": 4}
    nodes.sort(key=lambda r: (not r["kept"], order.get(r.get("tier"), 5),
                              r["latencyMs"] or 10 ** 9))
    return nodes, v6_unroutable


def apply_verification(nodes, verification, max_latency=None):
    if not verification:
        return nodes, 0, 0
    ok_map = {"%s:%s" % (v.get("server"), v.get("port")): v
              for v in verification.get("nodes", [])}
    passed = failed = 0
    for node in nodes:
        hit = ok_map.get("%s:%s" % (node["server"], node["port"]))
        if not hit:
            continue
        if hit.get("ok"):
            latency = hit.get("latencyMs", node.get("latencyMs"))
            node["tier"] = "tunnel"
            node["verified"] = True
            node["tunnelVerified"] = True
            node["latencyMs"] = latency
            # 真实握手通过时覆盖“已知坏段/未测速”等启发式结论
            node["kept"] = max_latency is None or latency is None or latency <= max_latency
            node["reason"] = None if node["kept"] else "隧道验证延迟超阈值"
            passed += 1
        else:
            node["tier"] = "tunnel_failed"
            node["verified"] = False
            node["kept"] = False
            node["tunnelVerified"] = False
            node["reason"] = "真实隧道握手失败: " + str(hit.get("error") or "超时")
            failed += 1
    return nodes, passed, failed


def make_health(results, nodes, published, max_latency, v6_unroutable, tunnel, ep):
    ports = {}
    for result in results:
        item = ports.setdefault(result["port"], {"port": result["port"], "ok": 0, "fail": 0})
        item["ok" if result["ok"] else "fail"] += 1
    verified = [n for n in nodes if n["verified"] and n["kept"]]
    unverified = [n for n in nodes if n["kept"] and not n["verified"]]
    slow = [n for n in nodes if n["verified"] and not n["kept"]]
    hints = []
    if not verified:
        hints.append("Runner 侧没有任何端点通过探测：可先勾选“跳过测速”发布，再确认 Runner 出口允许 UDP。")
    if v6_unroutable:
        hints.append("Runner 没有 IPv6 出口：IPv6 端点仍写入订阅，客户端有 IPv6 时才可用。")
    dead = [str(p["port"]) for p in ports.values() if p["ok"] == 0]
    if dead:
        hints.append("端口 " + " / ".join(dead) + " 全部无响应，已按端口剔除。")
    if slow:
        hints.append("%d 个端点超过 %dms 已剔除。" % (len(slow), max_latency))
    if ep.get("known_bad_segments"):
        hints.append("endpoints.json 标记了 %d 个“回包但握手失败”网段，已剔除。" %
                     len(ep["known_bad_segments"]))
    if tunnel.get("enabled"):
        hints.append("真实隧道握手验证：通过 %d / 失败 %d；tunnel 级节点优先。" %
                     (tunnel.get("passed", 0), tunnel.get("failed", 0)))
    hints.append(KERNEL_HINT)
    hints.append("若订阅导入后全部超时：核对 SNI、系统时间误差 < 60 秒、MTU。")
    return {
        "checkedAt": utc_stamp(), "sni": SNI, "testUrl": TEST_URL,
        "maxLatency": max_latency, "total": len(results),
        "verified": len(verified), "unverified": len(unverified),
        "published": published, "dropped": len(results) - published,
        "ports": sorted(ports.values(), key=lambda p: p["port"]),
        "tiers": {
            "tunnel": sum(1 for n in nodes if n.get("tier") == "tunnel"),
            "quic": sum(1 for n in nodes if n.get("tier") == "quic"),
            "tls": sum(1 for n in nodes if n.get("tier") == "tls"),
            "quic_only": sum(1 for n in nodes if n.get("tier") == "quic_only"),
        },
        "tunnel": tunnel, "nodes": nodes, "hints": hints,
    }


# --------------------------------------------------------------- outputs ---

def proxy_block(name, server, port, cfg, sni, mtu, chain_proxy, cc="bbr", network="h3"):
    ipv6_line = "\n    ipv6: %s" % cfg["ipv6"] if cfg.get("ipv6") else ""
    chain_line = "\n    dialer-proxy: 链式出口" if chain_proxy else ""
    network_line = "\n    network: h2" if network == "h2" else ""
    return (
        '  # %s\n'
        '  - name: "%s"\n'
        '    type: masque\n'
        '    server: %s\n'
        '    port: %d\n'
        '    private-key: %s\n'
        '    public-key: %s\n'
        '    ip: %s%s\n'
        '    uri: https://cloudflareaccess.com\n'
        '    mtu: %d\n'
        '    udp: true\n'
        '    remote-dns-resolve: true\n'
        '    congestion-controller: %s\n'
        '    dns: [ 1.1.1.1, 8.8.8.8 ]\n'
        '    sni: %s%s%s'
    ) % (name, name, q(server), port, cfg["privateKey"], cfg["publicKey"],
         cfg["ipv4"], ipv6_line, mtu, cc, sni, network_line, chain_line)


def masque_link(name, server, port, cfg, sni):
    def enc(value):
        return urllib.parse.quote(str(value), safe="").replace("%2C", ",")

    params = "&".join([
        "publicKey=" + enc(cfg["publicKey"]),
        "privateKey=" + enc(cfg["privateKey"]),
        "ip=" + enc(cfg["ipv4"]),
        "dns=" + enc("1.1.1.1, 8.8.8.8"),
        "udp=1", "cc=", "flag=" + enc("CDN"), "sni=" + enc(sni),
    ])
    host = "[%s]" % server if ":" in server else server
    return "masque://%s:%d?%s#%s" % (host, port, params, enc(name))


def build_groups(names, by_server, chain_proxy, test_url=TEST_URL):
    """按入口 IP 分层：每个入口选最快端口，自动选择只在入口组之间竞速。"""
    ind = lambda values, n=6: "\n".join(" " * n + "- %s" % value for value in values)
    entry_names = []
    blocks = []
    for server in sorted(by_server):
        gname = "入口 %s 最快端口" % server
        entry_names.append(gname)
        blocks.append(
            "  - name: %s\n    type: url-test\n    url: %s\n"
            "    interval: 300\n    tolerance: 50\n    timeout: 3000\n    lazy: true\n    proxies:\n%s"
            % (q(gname), test_url, ind(by_server[server]))
        )
    service_groups = [
        ("🤖 AI服务", ["🚀 节点选择", "♻️ 自动选择", "DIRECT"]),
        ("📹 油管视频", ["🚀 节点选择", "♻️ 自动选择", "🔄 故障转移"]),
        ("🎥 奈飞视频", ["🚀 节点选择", "♻️ 自动选择", "🔄 故障转移"]),
        ("🌍 国外媒体", ["🚀 节点选择", "♻️ 自动选择", "🎯 全球直连"]),
        ("📲 电报信息", ["🚀 节点选择", "♻️ 自动选择", "🎯 全球直连"]),
        ("Ⓜ️ 微软服务", ["🎯 全球直连", "🚀 节点选择", "♻️ 自动选择"]),
        ("🍎 苹果服务", ["🎯 全球直连", "🚀 节点选择", "♻️ 自动选择"]),
        ("🎯 全球直连", ["DIRECT", "🚀 节点选择", "♻️ 自动选择"]),
        ("🛑 全球拦截", ["REJECT", "DIRECT"]),
        ("🍃 应用净化", ["REJECT", "DIRECT"]),
        ("🐟 漏网之鱼", ["🚀 节点选择", "🎯 全球直连"]),
    ]
    top = [
        ("🚀 节点选择", ["♻️ 自动选择", "🔄 故障转移", "☑️ 手动切换", "DIRECT"]),
        ("♻️ 自动选择", entry_names),
        ("☑️ 手动切换", names),
        ("🔄 故障转移", names),
    ]
    if chain_proxy:
        top.append(("链式出口", chain_proxy))
    for gname, proxies in top + service_groups:
        kind = "url-test" if gname == "♻️ 自动选择" else "fallback" if gname == "🔄 故障转移" else "select"
        extra = ""
        if kind == "url-test":
            extra = "\n    url: %s\n    interval: 300\n    tolerance: 50\n    timeout: 3000\n    lazy: true" % test_url
        elif kind == "fallback":
            extra = "\n    url: %s\n    interval: 180\n    lazy: true" % test_url
        blocks.append("  - name: %s\n    type: %s%s\n    proxies:\n%s" %
                      (q(gname), kind, extra, ind(proxies)))
    return "\n".join(blocks)


def build_rules():
    mrs = ["private", "cn", "google", "youtube", "telegram", "github", "microsoft", "apple"]
    providers = "\n".join(
        '  %s: {type: http, behavior: domain, format: mrs, url: "%s/%s.mrs", interval: 86400}'
        % (name, MRS_BASE, name) for name in mrs
    )
    acl = {
        "acl_ad": "BanAD.list", "acl_ai": "Ruleset/OpenAi.list",
        "acl_media": "ProxyMedia.list", "acl_lan": "LocalAreaNetwork.list",
        "acl_cn": "ChinaDomain.list",
    }
    providers += "\n" + "\n".join(
        '  %s: {type: http, behavior: domain, format: text, url: "%s/%s", interval: 86400}'
        % (key, ACL_BASE, path) for key, path in acl.items()
    )
    rules = ["  - DOMAIN-SUFFIX,%s,🤖 AI服务" % domain for domain in AI_DOMAINS]
    rules += [
        "  - RULE-SET,acl_lan,🎯 全球直连",
        "  - RULE-SET,private,🎯 全球直连",
        "  - RULE-SET,cn,🎯 全球直连",
        "  - RULE-SET,acl_cn,🎯 全球直连",
        "  - RULE-SET,acl_ad,🛑 全球拦截",
        "  - RULE-SET,acl_ai,🤖 AI服务",
        "  - RULE-SET,youtube,📹 油管视频",
        "  - RULE-SET,telegram,📲 电报信息",
        "  - RULE-SET,github,🚀 节点选择",
        "  - RULE-SET,google,🚀 节点选择",
        "  - RULE-SET,microsoft,Ⓜ️ 微软服务",
        "  - RULE-SET,apple,🍎 苹果服务",
        "  - RULE-SET,acl_media,🌍 国外媒体",
        "  - GEOIP,LAN,🎯 全球直连,no-resolve",
        "  - GEOIP,CN,🎯 全球直连,no-resolve",
        "  - MATCH,🐟 漏网之鱼",
    ]
    return "\nrule-providers:\n%s\n\nrules:\n%s\n" % (providers, "\n".join(rules))


def render_yaml(template, selected, cfg, snis, mtu, chain_proxy, ipv6,
                cc="bbr", test_url=TEST_URL, network="h3"):
    names = ["WARP | %s | %d" % (s, p) for s, p in selected]
    by_server = {}
    for name, (server, port) in zip(names, selected):
        by_server.setdefault(server, []).append(name)
    proxies = "\n\n".join(
        proxy_block(name, server, port, cfg, snis[i % len(snis)], mtu, chain_proxy, cc, network)
        for i, (name, (server, port)) in enumerate(zip(names, selected))
    )
    groups = build_groups(names, by_server, chain_proxy, test_url)
    out = template
    for key, value in (
        ("__TIME__", local_stamp()), ("__BIND__", "127.0.0.1"),
        ("__IPV6__", "true" if ipv6 else "false"),
        ("__PROXIES__", proxies), ("__PROXY_GROUPS__", groups),
        ("__RULES_BLOCK__", build_rules()),
    ):
        out = out.replace(key, value)
    return out


def build_singbox(selected, cfg, snis, mtu, chain_proxy, test_url=TEST_URL):
    outbounds = []
    for i, (server, port) in enumerate(selected):
        outbound = {
            "type": "masque", "tag": "warp-%d" % i,
            "server": server, "server_port": port,
            "private_key": cfg["privateKey"], "public_key": cfg["publicKey"],
            "ipv4_address": cfg["ipv4"], "mtu": mtu, "sniff": True,
            "tls": {"server_name": snis[i % len(snis)], "enabled": True},
        }
        if cfg.get("ipv6"):
            outbound["ipv6_address"] = cfg["ipv6"]
        if chain_proxy:
            outbound["dialer"] = "chain"
        outbounds.append(outbound)
    outbounds.append({"type": "urltest", "tag": "auto", "outbounds":
                      ["warp-%d" % i for i in range(len(selected))],
                      "url": test_url, "interval": "5m", "tolerance": 50})
    outbounds.append({"type": "selector", "tag": "proxy",
                      "outbounds": ["auto"] + ["warp-%d" % i for i in range(len(selected))] + ["direct"]})
    outbounds.append({"type": "direct", "tag": "direct"})
    config = {
        "log": {"level": "info"},
        "dns": {"servers": ["https://223.5.5.5/dns-query", "https://1.1.1.1/dns-query"]},
        "inbounds": [{"type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1",
                      "listen_port": 7890, "sniff": True}],
        "outbounds": outbounds,
        "route": {"rules": [
            {"geoip": ["private", "cn"], "outbound": "direct"},
            {"ip_is_private": True, "outbound": "direct"},
        ], "final": "proxy"},
    }
    if chain_proxy:
        config["outbounds"].append({"type": "selector", "tag": "chain",
                                    "outbounds": chain_proxy + ["direct"]})
    return json.dumps(config, ensure_ascii=False, indent=2) + "\n"


# ------------------------------------------------------------------ token ---

def resolve_token(outdir, rotate):
    previous = read_json(os.path.join(outdir, "subscription.json"), {}) or {}
    token = str(previous.get("token") or "")
    if rotate or not token or not re.fullmatch(r"[a-f0-9]{32}", token):
        token = os.urandom(16).hex()
    return token


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


# -------------------------------------------------------------------- main ---

def main():
    parser = argparse.ArgumentParser(description="生成 WARP MASQUE 订阅与多客户端输出")
    parser.add_argument("config", help="usque config.json")
    parser.add_argument("outdir", help="输出目录")
    parser.add_argument("--endpoints", default=DEFAULT_ENDPOINTS, help="端点池 JSON")
    parser.add_argument("--template", default=DEFAULT_TEMPLATE, help="YAML 基础模板")
    parser.add_argument("--no-probe", action="store_true", help="跳过端点测速")
    parser.add_argument("--test-url", default=TEST_URL, help="url-test / 隧道探测地址")
    parser.add_argument("--cc", choices=("bbr", "cubic", "reno"), default="bbr",
                        help="MASQUE 拥塞控制算法")
    parser.add_argument("--max-latency", type=int, default=1200)
    parser.add_argument("--timeout", type=float, default=1.6)
    parser.add_argument("--top", type=int, default=0, help="只保留最快的前 N 个节点")
    parser.add_argument("--count", type=int, default=0, help="候选节点数量（0 = 全部）")
    parser.add_argument("--transport", choices=("h3", "h2"), default="h3")
    parser.add_argument("--h2-pool", action="store_true", help="H2 模式使用扩展地址池")
    parser.add_argument("--custom-endpoint", action="append", default=[], help="附加 Endpoint，可重复")
    parser.add_argument("--sni-pool", default="", help="逗号分隔的 SNI 候选，按节点轮换")
    parser.add_argument("--mtu", type=int, default=1280)
    parser.add_argument("--chain-proxy", default="", help="逗号分隔的 HTTP/SOCKS5 二级代理 URL")
    parser.add_argument("--no-ipv6", action="store_true", help="不生成 IPv6 节点")
    parser.add_argument("--keep-known-bad", action="store_true", help="保留已知回包但握手失败的网段")
    parser.add_argument("--verification-file", default="", help="verify_tunnel.py 输出")
    parser.add_argument("--sub-token", default="", help="指定订阅 token（留空则读取/生成）")
    parser.add_argument("--rotate-token", action="store_true", help="强制轮换订阅路径")
    args = parser.parse_args()

    cfg_in = load_config(args.config)
    cfg = {
        "privateKey": str(cfg_in["private_key"]).strip(),
        "publicKey": pem_body(cfg_in["endpoint_pub_key"]),
        "ipv4": str(cfg_in["ipv4"]).strip(),
        "ipv6": str(cfg_in.get("ipv6") or "").strip(),
    }
    ep = load_endpoints(args.endpoints)
    template = read_text(args.template)
    if "__PROXIES__" not in template:
        raise SystemExit("基础模板缺少 __PROXIES__ 占位符: " + args.template)
    include_v6 = bool(cfg["ipv6"]) and not args.no_ipv6
    snis = [s.strip() for s in args.sni_pool.split(",") if s.strip()] or [SNI] + [
        s for s in ep.get("sni_candidates", []) if s != SNI]
    chain = [s.strip() for s in args.chain_proxy.split(",") if s.strip()]
    candidates = build_candidates(ep, args.transport, args.h2_pool,
                                  args.custom_endpoint, include_v6, args.count)
    outdir = args.outdir
    os.makedirs(outdir, exist_ok=True)

    verification = read_json(args.verification_file) if args.verification_file else None
    tunnel = {"enabled": bool(verification)}
    if args.no_probe:
        nodes = [dict(server=s, port=p, family=family(s), ok=False, latencyMs=None,
                      method="跳过", tier="unverified", error=None, unroutable=False,
                      verified=False, kept=True, reason="跳过测速") for s, p in candidates]
        results = nodes
        v6_unroutable = False
    else:
        has_ipv6 = include_v6 and host_has_ipv6(ep)
        print("Runner IPv6 出口:", "有" if has_ipv6 else "无")
        v4_nodes = [c for c in candidates if family(c[0]) == "v4"]
        v6_nodes = [c for c in candidates if family(c[0]) == "v6"]
        results = probe_all(v4_nodes + (v6_nodes if has_ipv6 else []), args.timeout)
        if not has_ipv6:
            results += [dict(server=s, port=p, family="v6", ok=False, latencyMs=None,
                             method="跳过", tier="unverified", error="Runner 无 IPv6 出口",
                             unroutable=True) for s, p in v6_nodes]
        nodes, v6_unroutable = classify(results, args.max_latency, has_ipv6, ep,
                                        args.keep_known_bad)
        if verification:
            nodes, tunnel["passed"], tunnel["failed"] = apply_verification(
                nodes, verification, args.max_latency)

    kept = [(n["server"], n["port"]) for n in nodes if n["kept"]]
    selected = kept or candidates
    if args.top and args.top > 0:
        selected = selected[:args.top]
    keep_set = set(selected)
    for node in nodes:
        if (node["server"], node["port"]) in keep_set:
            latency = node.get("latencyMs")
            prefix = {"tunnel": "隧道已验证", "quic": "QUIC 已验证", "tls": "TLS 可达",
                      "unverified": "未测速"}.get(node.get("tier"), "已验证")
            node["publishedNote"] = ("%s · %sms" % (prefix, latency)) if latency else prefix

    yaml_text = render_yaml(template, selected, cfg, snis, args.mtu, chain, include_v6,
                            args.cc, args.test_url, args.transport)
    links_text = "\n".join(
        masque_link("WARP | %s | %d" % (s, p), s, p, cfg, snis[i % len(snis)])
        for i, (s, p) in enumerate(selected)
    ) + "\n"
    health = make_health(results, nodes, len(selected), args.max_latency,
                         v6_unroutable, tunnel, ep)
    if not kept:
        health["fallback"] = True

    token = args.sub_token or resolve_token(outdir, args.rotate_token)
    with open(os.path.join(outdir, "warp-masque.yaml"), "w", encoding="utf-8") as handle:
        handle.write(yaml_text)
    with open(os.path.join(outdir, "sub-%s.yaml" % token), "w", encoding="utf-8") as handle:
        handle.write(yaml_text)
    with open(os.path.join(outdir, "warp-masque-links.txt"), "w", encoding="utf-8") as handle:
        handle.write(links_text)
    singbox_text = build_singbox(selected, cfg, snis, args.mtu, chain, args.test_url)
    with open(os.path.join(outdir, "warp-masque.sing-box.json"), "w", encoding="utf-8") as handle:
        handle.write(singbox_text)
    with open(os.path.join(outdir, "sub-%s.sing-box.json" % token), "w", encoding="utf-8") as handle:
        handle.write(singbox_text)
    with open(os.path.join(outdir, "health.json"), "w", encoding="utf-8") as handle:
        json.dump(health, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    history_path = os.path.join(outdir, "health-history.json")
    history = read_json(history_path, []) or []
    if not isinstance(history, list):
        history = []
    history.insert(0, {"checkedAt": health["checkedAt"], "total": health["total"],
                       "verified": health["verified"], "published": health["published"],
                       "tiers": health["tiers"]})
    write_json(history_path, history[:30])
    write_json(os.path.join(outdir, "subscription.json"), {
        "token": token, "path": "configs/sub-%s.yaml" % token,
        "singboxPath": "configs/sub-%s.sing-box.json" % token,
        "generatedAt": utc_stamp(), "rotatable": True,
        "note": "订阅地址含私钥。轮换 token 后旧路径立即失效。",
    })

    best = next((n for n in nodes if n["kept"] and n.get("latencyMs")), None)
    meta = {
        "generatedAt": utc_stamp(), "generatedAtLocal": local_stamp(),
        "nodes": len(selected), "verified": health["verified"],
        "unverified": health["unverified"], "dropped": health["dropped"],
        "probed": not args.no_probe, "subscriptionPath": "configs/sub-%s.yaml" % token,
        "token": token,
        "bestEndpoint": {"server": best["server"], "port": best["port"],
                         "latencyMs": best["latencyMs"]} if best else None,
        "tunnel": tunnel, "transport": args.transport, "kernel": KERNEL_HINT,
        "testUrl": args.test_url, "cc": args.cc,
    }
    write_json(os.path.join(outdir, "meta.json"), meta)
    print("生成 %d 个 MASQUE 节点 -> %s" % (len(selected), outdir))
    print("订阅路径: %s" % meta["subscriptionPath"])
    print("输出: warp-masque.yaml / sub-<token>.yaml / sub-<token>.sing-box.json / links.txt / health.json / meta.json")


if __name__ == "__main__":
    main()
