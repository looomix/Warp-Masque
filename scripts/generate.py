#!/usr/bin/env python3
"""把 usque 的 config.json 转换成 WARP / MASQUE 订阅与多客户端输出。

Usage:
    python3 scripts/generate.py <config.json> <outdir> [options]

输出（位于 <outdir>）:
    warp-masque.yaml             Mihomo / Clash.Meta MASQUE 订阅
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
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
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
    "h2_v4": ["162.159.198.3", "162.159.198.90", "162.159.198.171", "162.159.198.254"],
    "h2_v6": [], "h2_ports": [443, 8443, 2053, 2096, 2087, 2083],
    "known_bad_segments": ["162.159.194", "162.159.196", "162.159.197", "162.159.204",
                           "2606:4700:102", "2606:4700:105"],
    "sni_candidates": ["www.cloudflareaccess.com", "speed.cloudflare.com",
                       "zt-masque.cloudflareclient.com"],
}
TEST_URL = "https://cloudflare.com/cdn-cgi/trace"
BEIJING = timezone(timedelta(hours=8))
QUIC_PROBE_VERSION = b"\x00\x00\x00\x02"
SNI = "www.cloudflareaccess.com"
FRONT_GROUP = "🧩 前置跳"
CHAIN_GROUP = "链式出口"
KERNEL_HINT = "MASQUE 出站需要 Mihomo Alpha 内核（>= 1.19.0-alpha）；稳定版会报 unknown proxy type"
NO_ROUTE_CODES = {101, 113, 51, 65, 10051, 10065}
MRS_BASE = "https://cdn.jsdelivr.net/gh/MetaCubeX/meta-rules-dat@meta/geo/geosite"
GEOIP_MRS_BASE = "https://cdn.jsdelivr.net/gh/MetaCubeX/meta-rules-dat@meta/geo/geoip"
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
    """读取端点池。文件缺失时用内置兜底并告警；关键字段为空直接报错，避免发布空订阅。"""
    data = read_json(path, None)
    if data is None:
        print("警告：未找到端点池 %s，改用内置兜底；请检查 configs/endpoints.json" % path,
              file=sys.stderr)
        data = {}
    if not isinstance(data, dict):
        print("警告：端点池 %s 格式不是对象，改用内置兜底" % path, file=sys.stderr)
        data = {}
    merged = {key: list(value) for key, value in FALLBACK.items()}
    for key, value in data.items():
        # 显式给出的空列表是有效配置（例如 "v6": [] 表示不发布 IPv6 端点），
        # 不能被兜底值悄悄填回来，否则下面的“关键字段为空”校验永远不触发。
        if key in merged and isinstance(value, list):
            merged[key] = list(value)
    if not merged.get("v4") and not merged.get("v6"):
        raise SystemExit("端点池为空：%s 缺少 v4 / v6 候选" % path)
    if not merged.get("ports"):
        raise SystemExit("端点池缺少 ports：%s" % path)
    return merged


def family(server):
    return "v6" if ":" in server else "v4"


def net_error(exc):
    code = getattr(exc, "errno", None) or getattr(exc, "winerror", None)
    if code in NO_ROUTE_CODES:
        return "unroutable"
    return (str(exc)[:60] or type(exc).__name__)


def udp_probe(host, port=443, timeout=1.0):
    """能否向该地址发起 UDP 连接（不实际发包），用于判断本机是否有对应出口。"""
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        sock.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def tcp_probe(host, port=443, timeout=1.5):
    """TCP 出口探测，用于 H2（TLS）和 IPv6 双轨判断。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def host_has_ipv6(ep, transport="h3"):
    v6 = ep.get("v6") or []
    if not v6:
        return False
    host = v6[0]
    if transport == "h2":
        return tcp_probe(host)
    return udp_probe(host) or (transport == "both" and tcp_probe(host))


HOSTNAME_RE = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")


def valid_sni(value):
    """SNI 只能是域名，避免把任意文本写进 YAML。"""
    text = str(value or "").strip().lower()
    return bool(text) and len(text) <= 253 and bool(HOSTNAME_RE.fullmatch(text))


# --------------------------------------------------------- candidate pool ---

def node_name(server, port, network="h3"):
    return ("WARP H2 | %s | %d" if network == "h2" else "WARP | %s | %d") % (server, port)


def build_candidates(ep, transport="h3", h2_pool=False, custom=None,
                     include_v6=True, count=0, failures=None):
    if transport not in ("h3", "h2", "both"):
        raise ValueError("未知传输模式: " + transport)

    def make_pool(network, use_h2_pool):
        if network == "h2":
            if use_h2_pool:
                v4 = list(ep.get("h2_v4") or ep.get("v4") or [])
                v6 = list(ep.get("h2_v6") or ep.get("v6") or [])
            else:
                v4, v6 = list(ep.get("v4") or []), list(ep.get("v6") or [])
            # H2 走 TCP/TLS；端口池与 H3 的 UDP 端口不同，不能复用 ep["ports"]。
            ports = list(ep.get("h2_ports") or FALLBACK["h2_ports"])
        else:
            v4, v6 = list(ep.get("v4") or []), list(ep.get("v6") or [])
            ports = list(ep.get("ports") or [])
        if not ports:
            raise SystemExit("端点池缺少端口: " + str(network))
        servers = v4 + (v6 if include_v6 else [])
        for extra in (custom or []):
            extra = str(extra).strip()
            if extra and extra not in servers:
                servers.append(extra)
        if network == "h2":
            return [(s, p, "h2") for s in servers for p in ports]
        return [(s, p) for s in servers for p in ports]

    if transport == "both":
        h3 = make_pool("h3", False)
        h2 = make_pool("h2", h2_pool)
        # 同一 server:port 已经由 H3 占用时不再生成 H2 节点，避免同名/同终点歧义。
        seen = {(s, p) for s, p in h3}
        h2 = [item for item in h2 if (item[0], item[1]) not in seen]
        candidates = h3 + h2
    else:
        candidates = make_pool(transport, h2_pool and transport == "h2")
    return select_candidates(candidates, count, ep, failures)


def rank_key(pair, bad_prefixes, failures):
    """候选排序：坏段最后 > 近期失败最后 > IPv4 优先 > 常用入口/端口优先。"""
    server, port = pair[0], pair[1]
    bad = 1 if bad_prefixes and server.startswith(bad_prefixes) else 0
    failed = 1 if failures.get("%s:%s" % (server, port), 0) >= 2 else 0
    v6 = 1 if family(server) == "v6" else 0
    port_rank = 0 if port == 443 else 1 if port in (500, 8443, 4500) else 2
    preferred = 0 if ".198." in server or ":103::" in server else 1
    return (bad, failed, v6, preferred, port_rank, server, port)


def select_candidates(candidates, count, ep, failures=None):
    """已知可用入口优先 + 入口轮转分散，不复制组合凑数。

    无论是否限量都返回排好序的结果，保证同一输入每次生成同样的 YAML；
    count 只决定取前多少个，不会让某一个入口占满名额。
    """
    failures = failures or {}
    bad_prefixes = tuple(ep.get("known_bad_segments") or [])
    rank = lambda pair: rank_key(pair, bad_prefixes, failures)
    ordered = sorted(candidates, key=rank)
    if not count or count <= 0 or count >= len(ordered):
        return ordered
    buckets = {}
    for pair in ordered:
        buckets.setdefault(pair[0], []).append(pair)
    keys = sorted(buckets, key=lambda key: rank(buckets[key][0]))
    picked = []
    while len(picked) < count:
        added = False
        for key in keys:
            if not buckets[key]:
                continue
            picked.append(buckets[key].pop(0))
            added = True
            if len(picked) >= count:
                break
        if not added:
            break
    return picked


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


def probe(server, port, timeout, sni=SNI, network="h3"):
    base = {"server": server, "port": port, "family": family(server)}
    if network == "h2":
        # H2 是 TCP/TLS 传输，不能拿 QUIC 版本协商去判断，否则 2053 等
        # 只开 TLS 的端口会在测速阶段被全部误杀。
        latency, error = probe_tls(server, port, timeout, sni)
        if latency is not None:
            return dict(base, ok=True, latencyMs=latency, method="tls",
                        tier="tls", error=None, unroutable=False)
        return dict(base, ok=False, latencyMs=None, method="tls",
                    tier="unreachable", error=error,
                    unroutable=error == "unroutable")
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
        return list(pool.map(
            lambda n: probe(n[0], n[1], timeout,
                            network=n[2] if len(n) > 2 else "h3"),
            nodes))


def classify(results, max_latency, has_ipv6, ep):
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
        if known_bad:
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
    """合并真实隧道验证结果。

    ok=True 升级为 tunnel 级；ok=False 剔除；ok=None / skipped 表示 Runner 没有
    对应网络的出口（例如没有 IPv6 时无法验证 v6 节点），保持原有判定不动。
    """
    if not verification:
        return nodes, 0, 0
    raw_nodes = verification.get("nodes") if isinstance(verification, dict) else None
    if not isinstance(raw_nodes, list):
        raise SystemExit("隧道验证结果缺少 nodes 数组")
    ok_map = {}
    for value in raw_nodes:
        if not isinstance(value, dict):
            continue
        server, port = value.get("server"), value.get("port")
        if server and port is not None:
            ok_map["%s:%s" % (server, port)] = value
    passed = failed = 0
    for node in nodes:
        hit = ok_map.get("%s:%s" % (node["server"], node["port"]))
        if not hit:
            continue
        if hit.get("skipped") or hit.get("ok") is None:
            node["tunnelVerified"] = None
            continue
        if hit.get("ok") is True:
            latency = hit.get("latencyMs", node.get("latencyMs"))
            if not isinstance(latency, (int, float)):
                latency = node.get("latencyMs")
            node["tier"] = "tunnel"
            node["verified"] = True
            node["tunnelVerified"] = True
            node["latencyMs"] = latency
            # colo/出口 IP 来自 trace，只对 Runner 这条网络路径成立，仅作诊断。
            if hit.get("colo"):
                node["colo"] = str(hit["colo"])
            if hit.get("exitIp"):
                node["exitIp"] = str(hit["exitIp"])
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


def make_health(results, nodes, published, max_latency, v6_unroutable, tunnel, ep,
                probed=True, snis=None, test_url=None):
    ports = {}
    for result in results:
        item = ports.setdefault(result["port"], {"port": result["port"], "ok": 0, "fail": 0})
        item["ok" if result["ok"] else "fail"] += 1
    verified = [n for n in nodes if n["verified"] and n["kept"]]
    unverified = [n for n in nodes if n["kept"] and not n["verified"]]
    slow = [n for n in nodes if n["verified"] and not n["kept"]]
    hints = []
    if not probed:
        hints.append("本次跳过测速：按入口/端口优先级与最近失败记录排序发布，实际延迟与可用性未知。")
    else:
        if not verified:
            if any(n["verified"] for n in nodes):
                hints.append("全部端点都因超过 %dms 或握手失败被剔除，可按需放宽阈值。" % max_latency)
            else:
                hints.append("Runner 侧没有任何端点通过探测：可先勾选“跳过测速”发布，再确认 Runner 出口允许 UDP。")
        if v6_unroutable:
            hints.append("Runner 没有 IPv6 出口：IPv6 端点仍写入订阅，客户端有 IPv6 时才可用。")
        dead = [str(p["port"]) for p in ports.values() if p["ok"] == 0]
        if dead:
            hints.append("端口 " + " / ".join(dead) + " 全部无响应，已按端口剔除。")
        if slow:
            hints.append("%d 个端点超过 %dms 已剔除。" % (len(slow), max_latency))
        bad_prefixes = tuple(ep.get("known_bad_segments") or [])
        if bad_prefixes and any(r["server"].startswith(bad_prefixes) for r in results):
            hints.append("endpoints.json 标记了 %d 个“回包但握手失败”网段，本次命中并剔除。" %
                         len(bad_prefixes))
    if tunnel.get("enabled"):
        skipped = int(tunnel.get("skipped") or 0)
        hints.append("真实隧道握手验证：通过 %d / 失败 %d%s；tunnel 级节点优先。" %
                     (tunnel.get("passed", 0), tunnel.get("failed", 0),
                      "，跳过 %d（Runner 无对应出口）" % skipped if skipped else ""))
    # colo 不是端点的固定属性：Cloudflare 任播让同一 IP 在不同网络落到不同机房，
    # 所以这里只记录「Runner 视角」的分布，供排障与跨机房抽查，不写进订阅。
    colo_counts = {}
    for node in nodes:
        if node.get("colo"):
            colo_counts[node["colo"]] = colo_counts.get(node["colo"], 0) + 1
    hints.append(KERNEL_HINT)
    hints.append("若订阅导入后全部超时：核对 SNI、系统时间误差 < 60 秒、MTU。")
    return {
        "checkedAt": utc_stamp(), "sni": ",".join(snis or [SNI]),
        "testUrl": test_url or TEST_URL,
        "maxLatency": max_latency, "total": len(results),
        "verified": len(verified), "unverified": len(unverified),
        "published": published, "dropped": len(results) - published,
        "skipped": not probed,
        "ports": sorted(ports.values(), key=lambda p: p["port"]),
        "tiers": {
            "tunnel": sum(1 for n in nodes if n.get("tier") == "tunnel"),
            "quic": sum(1 for n in nodes if n.get("tier") == "quic"),
            "tls": sum(1 for n in nodes if n.get("tier") == "tls"),
            "quic_only": sum(1 for n in nodes if n.get("tier") == "quic_only"),
        },
        "tunnel": tunnel, "nodes": nodes,
        "observedColo": {"source": "runner", "counts": colo_counts},
        "hints": hints,
    }


# --------------------------------------------------------------- outputs ---

def proxy_block(name, server, port, cfg, sni, mtu, dialer=None, cc="bbr", network="h3"):
    ipv6_line = "\n    ipv6: %s" % cfg["ipv6"] if cfg.get("ipv6") else ""
    dialer_line = "\n    dialer-proxy: %s" % dialer if dialer else ""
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
         cfg["ipv4"], ipv6_line, mtu, cc, q(sni), network_line, dialer_line)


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


def build_chain_proxies(urls):
    """把 http(s)/socks5 二级代理 URL 转成真正的 proxy 条目。

    策略组只能引用已定义的节点名，直接塞 URL 会被 mihomo 拒绝
    （'socks5://...' not found），所以必须先落成 proxy 再进组。
    """
    entries = []
    for index, raw in enumerate(urls, 1):
        value = str(raw).strip()
        if not value:
            continue
        parts = urllib.parse.urlsplit(value)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https", "socks5", "socks5h"):
            raise SystemExit("二级代理只支持 http/https/socks5/socks5h: " + value)
        if not parts.hostname or not parts.port:
            raise SystemExit("二级代理缺少主机或端口: " + value)
        entry = {
            "name": "链式出口 %d" % index,
            "type": "socks5" if scheme.startswith("socks5") else "http",
            "server": parts.hostname,
            "port": parts.port,
        }
        if scheme == "https":
            entry["tls"] = True
        if parts.username:
            entry["username"] = urllib.parse.unquote(parts.username)
        if parts.password:
            entry["password"] = urllib.parse.unquote(parts.password)
        entries.append(entry)
    return entries


def chain_block(entry):
    text = '  - name: "%s"\n    type: %s\n    server: %s\n    port: %d' % (
        entry["name"], entry["type"], q(entry["server"]), entry["port"])
    if entry.get("tls"):
        text += "\n    tls: true"
    if entry.get("username"):
        text += '\n    username: "%s"' % entry["username"].replace('"', '\\"')
    if entry.get("password"):
        text += '\n    password: "%s"' % entry["password"].replace('"', '\\"')
    return text


def build_groups(names, by_server, chain_names, test_url=TEST_URL, front_names=()):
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
        ("🌍 国外媒体", ["🚀 节点选择", "♻️ 自动选择", "🎯 全球直连"]),
        ("📲 电报信息", ["🚀 节点选择", "♻️ 自动选择", "🎯 全球直连"]),
        ("Ⓜ️ 微软服务", ["🎯 全球直连", "🚀 节点选择", "♻️ 自动选择"]),
        ("🍎 苹果服务", ["🎯 全球直连", "🚀 节点选择", "♻️ 自动选择"]),
        ("🎯 全球直连", ["DIRECT", "🚀 节点选择", "♻️ 自动选择"]),
        ("🛑 全球拦截", ["REJECT", "DIRECT"]),
        ("🐟 漏网之鱼", ["🚀 节点选择", "🎯 全球直连"]),
    ]
    top = [
        ("🚀 节点选择", ["♻️ 自动选择", "🔄 故障转移", "☑️ 手动切换", "DIRECT"]),
        ("♻️ 自动选择", entry_names),
        ("☑️ 手动切换", names),
        ("🔄 故障转移", names),
    ]
    if chain_names:
        top.append((CHAIN_GROUP, chain_names))
    if front_names:
        # 前置跳额外生成一个 url-test 组供其他节点 dialer-proxy 引用；
        # 跳板节点本身仍出现在 手动切换 / 故障转移 里，可直接选用。
        blocks.append(
            "  - name: %s\n    type: url-test\n    url: %s\n    interval: 300\n"
            "    tolerance: 50\n    timeout: 3000\n    lazy: true\n    proxies:\n%s"
            % (q(FRONT_GROUP), test_url, ind(front_names))
        )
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


def parse_direct_domains(raw):
    """把逗号/空白分隔的域名列表规范化；支持 *.example.com。"""
    values = [part for part in re.split(r"[,，\s]+", str(raw or "").strip()) if part]
    domains, seen = [], set()
    for value in values:
        domain = value.strip().lower()
        if domain.startswith("*."):
            domain = domain[2:]
        if domain.startswith("."):
            domain = domain[1:]
        if (not domain or len(domain) > 253
                or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
                                    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*", domain)):
            raise SystemExit("自定义直连域名无效（只支持域名或 *.域名）: " + value)
        if domain not in seen:
            seen.add(domain)
            domains.append(domain)
    return domains


def parse_direct_cidrs(raw):
    """把 IP/CIDR 列表规范化；裸 IP 自动补 /32 或 /128。"""
    values = [part for part in re.split(r"[,，\s]+", str(raw or "").strip()) if part]
    cidrs, seen = [], set()
    for value in values:
        try:
            network = ipaddress.ip_network(value.strip(), strict=False)
        except ValueError:
            raise SystemExit("自定义直连 CIDR 无效: " + value)
        text = str(network)
        if text not in seen:
            seen.add(text)
            cidrs.append(text)
    return cidrs


def build_dns_policy(direct_domains=()):
    """给自定义直连域名指定国内 DNS，避免 fake-ip/远端解析绕一圈。"""
    lines = []
    for domain in direct_domains:
        for key in (domain, "+." + domain):
            lines.append('    "%s":\n      - https://223.5.5.5/dns-query\n'
                         '      - https://1.12.12.12/dns-query' % key)
    return "\n".join(lines) + ("\n" if lines else "")


def build_rules(direct_domains=(), direct_cidrs=()):
    rules = []
    rules += ["  - DOMAIN-SUFFIX,%s,🎯 全球直连" % domain for domain in direct_domains]
    rules += ["  - %s,%s,🎯 全球直连,no-resolve"
              % ("IP-CIDR6" if ":" in cidr else "IP-CIDR", cidr)
              for cidr in direct_cidrs]
    rules += ["  - DOMAIN-SUFFIX,%s,🤖 AI服务" % domain for domain in AI_DOMAINS]
    mrs = ["private", "cn", "google", "youtube", "telegram", "github", "microsoft", "apple"]
    providers = "\n".join(
        '  %s: {type: http, behavior: domain, format: mrs, url: "%s/%s.mrs", interval: 86400}'
        % (name, MRS_BASE, name) for name in mrs
    )
    geoip = {"geoip_lan": "private", "geoip_cn": "cn"}
    providers += "\n" + "\n".join(
        '  %s: {type: http, behavior: ipcidr, format: mrs, url: "%s/%s.mrs", interval: 86400}'
        % (key, GEOIP_MRS_BASE, name) for key, name in geoip.items()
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
        "  - RULE-SET,geoip_lan,🎯 全球直连",
        "  - RULE-SET,geoip_cn,🎯 全球直连",
        "  - MATCH,🐟 漏网之鱼",
    ]
    return "\nrule-providers:\n%s\n\nrules:\n%s\n" % (providers, "\n".join(rules))


def pick_fronts(selected, count):
    """挑选前置跳节点：只取 H3 IPv4、每个入口一个，返回 node_name 列表。

    前置跳让其他节点先经另一个 WARP 出站再连目标端点，用来绕开入口
    ip:port 被单独封锁的情况；代价是多一跳握手，延迟略增。
    """
    if not count:
        return []
    fronts, seen = [], set()
    for item in selected:
        server, port = item[0], item[1]
        net = item[2] if len(item) > 2 else "h3"
        if net != "h3" or family(server) != "v4" or server in seen:
            continue
        seen.add(server)
        fronts.append(node_name(server, port, "h3"))
        if len(fronts) >= count:
            break
    if len(fronts) < count:
        raise SystemExit(
            "前置跳需要 %d 个不同的 H3 IPv4 入口，当前只有 %d 个；请减少前置跳数量或增加节点"
            % (count, len(fronts)))
    if len(selected) <= len(fronts):
        raise SystemExit("前置跳数量必须小于发布节点数，否则没有节点使用前置跳")
    return fronts


def render_yaml(template, selected, cfg, snis, mtu, chain_urls, ipv6,
                cc="bbr", test_url=TEST_URL, network="h3",
                direct_domains=(), direct_cidrs=(), fronts=()):
    if not selected:
        raise SystemExit("没有可发布的节点")
    if not snis:
        raise SystemExit("SNI 候选为空")
    names = []
    networks = []
    for item in selected:
        server, port = item[0], item[1]
        net = item[2] if len(item) > 2 else network
        names.append(node_name(server, port, net))
        networks.append(net)
    by_server = {}
    for name, item in zip(names, selected):
        by_server.setdefault(item[0], []).append(name)
    chains = build_chain_proxies(chain_urls)
    if chains and fronts:
        raise SystemExit("前置跳与二级代理不能同时启用：每个节点只能有一个 dialer-proxy")
    chain_names = [entry["name"] for entry in chains]
    front_set = set(fronts)
    blocks = []
    for i, (name, item) in enumerate(zip(names, selected)):
        if chains:
            dialer = CHAIN_GROUP
        elif fronts and name not in front_set:
            dialer = FRONT_GROUP
        else:
            dialer = None
        blocks.append(proxy_block(name, item[0], item[1], cfg, snis[i % len(snis)], mtu,
                                  dialer, cc, networks[i]))
    blocks += [chain_block(entry) for entry in chains]
    proxies = "\n\n".join(blocks)
    groups = build_groups(names, by_server, chain_names, test_url, fronts)
    out = template
    for key, value in (
        ("__TIME__", local_stamp()), ("__BIND__", "127.0.0.1"),
        ("__IPV6__", "true" if ipv6 else "false"),
        ("__PROXIES__", proxies), ("__PROXY_GROUPS__", groups),
        ("__RULES_BLOCK__", build_rules(direct_domains, direct_cidrs)),
        ("__CUSTOM_DNS__", build_dns_policy(direct_domains)),
    ):
        out = out.replace(key, value)
    return out



# ------------------------------------------------------------------ token ---

def load_history(outdir, fallbacks=()):
    """读取上一次发布的探测历史（CI 里 outdir 每次都是空的）。"""
    for base in (outdir,) + tuple(fallbacks):
        data = read_json(os.path.join(base, "health-history.json"), None)
        if isinstance(data, list):
            return data
    return []


def history_failures(history, runs=5):
    """汇总最近几次的失败端点，用于把“反复挂”的入口排到后面。"""
    totals = {}
    for entry in list(history)[:runs]:
        fails = entry.get("fails") if isinstance(entry, dict) else None
        if not isinstance(fails, dict):
            continue
        for key, count in fails.items():
            if isinstance(count, int) and count > 0:
                totals[key] = totals.get(key, 0) + count
    return totals


def resolve_token(outdir, rotate, fallbacks=()):
    """复用已发布的 token，避免每次运行都换订阅地址。

    CI 里 outdir（dist/）每次都是空的，所以还要看仓库里已发布的
    configs/subscription.json，只有显式 --rotate-token 才换新地址。
    """
    token = ""
    for base in (outdir,) + tuple(fallbacks):
        data = read_json(os.path.join(base, "subscription.json"), {}) or {}
        candidate = str(data.get("token") or "")
        if re.fullmatch(r"[a-f0-9]{32}", candidate):
            token = candidate
            break
    if rotate or not token:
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
    parser.add_argument("--count", type=int, default=0,
                        help="节点数量上限（0 = 端点池全部组合，默认 8 入口 × 7 端口 = 56）")
    parser.add_argument("--transport", choices=("h3", "h2", "both"), default="h3",
                        help="h3、h2，或 both（一份订阅同时包含 H3 与 H2）")
    parser.add_argument("--h2-pool", action="store_true", help="H2 使用扩展地址池")
    parser.add_argument("--custom-endpoint", action="append", default=[], help="附加 Endpoint，可重复")
    parser.add_argument("--sni-pool", default="", help="逗号分隔的 SNI 候选，按节点轮换")
    parser.add_argument("--mtu", type=int, default=1280)
    parser.add_argument("--chain-proxy", default="", help="逗号分隔的 HTTP/SOCKS5 二级代理 URL")
    parser.add_argument("--direct-domains", default="",
                        help="逗号分隔的自定义直连域名，支持 *.example.com")
    parser.add_argument("--direct-cidrs", default="",
                        help="逗号分隔的自定义直连 CIDR，裸 IP 自动补全长前缀")
    parser.add_argument("--no-ipv6", action="store_true", help="不生成 IPv6 节点")
    parser.add_argument("--front-hop", type=int, default=0,
                        help="前置跳节点数（0 = 关闭；其余节点经该组再连端点）")
    parser.add_argument("--verification-file", default="", help="verify_tunnel.py 输出")
    parser.add_argument("--sub-token", default="", help="指定订阅 token（留空则读取/生成）")
    parser.add_argument("--rotate-token", action="store_true", help="强制轮换订阅路径")
    args = parser.parse_args()

    if args.timeout <= 0:
        parser.error("--timeout 必须大于 0")
    if not 1200 <= args.mtu <= 1500:
        parser.error("--mtu 应在 1200-1500 之间")
    if args.max_latency <= 0:
        parser.error("--max-latency 必须大于 0")
    if args.count < 0 or args.count > 500:
        parser.error("--count 应在 0-500 之间")
    if args.front_hop < 0 or args.front_hop > 8:
        parser.error("--front-hop 应在 0-8 之间")
    if args.front_hop and args.transport == "h2":
        parser.error("H2 模式没有 H3 入口，不能启用前置跳")
    if args.sub_token and not re.fullmatch(r"[a-f0-9]{32}", args.sub_token):
        parser.error("--sub-token 必须是 32 位小写十六进制")
    # 空字符串（workflow 里留空的输入就是 ""）不能写进 url-test：YAML 里会成为空 url，
    # 客户端健康检查直接失效，而 health.json 又会悄悄回退到默认值，两边不一致。
    args.test_url = (args.test_url or "").strip() or TEST_URL
    if not re.match(r"^https?://", args.test_url):
        parser.error("--test-url 必须以 http:// 或 https:// 开头")

    cfg_in = load_config(args.config)
    cfg = {
        "privateKey": str(cfg_in["private_key"]).strip(),
        "publicKey": pem_body(cfg_in["endpoint_pub_key"]),
        "ipv4": str(cfg_in["ipv4"]).strip(),
        "ipv6": str(cfg_in.get("ipv6") or "").strip(),
    }
    if not cfg["privateKey"] or not cfg["publicKey"] or not cfg["ipv4"]:
        raise SystemExit("config.json 的 private_key / endpoint_pub_key / ipv4 不能为空")
    ep = load_endpoints(args.endpoints)
    template = read_text(args.template)
    if "__PROXIES__" not in template:
        raise SystemExit("基础模板缺少 __PROXIES__ 占位符: " + args.template)
    direct_domains = parse_direct_domains(args.direct_domains)
    direct_cidrs = parse_direct_cidrs(args.direct_cidrs)
    include_v6 = bool(cfg["ipv6"]) and not args.no_ipv6
    snis = [s.strip() for s in args.sni_pool.split(",") if s.strip()] or [SNI] + [
        s for s in ep.get("sni_candidates", []) if s != SNI]
    snis = [s for s in snis if valid_sni(s)]
    if not snis:
        raise SystemExit("SNI 候选为空或格式无效")
    chain = [s.strip() for s in args.chain_proxy.split(",") if s.strip()]
    # 历史失败要在选点之前读，否则限量节点永远按静态顺序挑选。
    history = load_history(args.outdir, [os.path.join(ROOT, "configs")])
    failures = history_failures(history)
    candidates = build_candidates(ep, args.transport, args.h2_pool,
                                  args.custom_endpoint, include_v6, args.count,
                                  failures)
    if not candidates:
        raise SystemExit("没有可用节点：请检查 endpoints.json 或 Endpoint 范围")
    outdir = args.outdir
    os.makedirs(outdir, exist_ok=True)

    verification = None
    if args.verification_file:
        verification = read_json(args.verification_file)
        if not isinstance(verification, dict):
            raise SystemExit("无法读取隧道验证结果: " + args.verification_file)
    tunnel = {"enabled": bool(verification)}
    bad_prefixes = tuple(ep.get("known_bad_segments") or [])
    if args.no_probe:
        # 不测速时仍然剔除已知坏段：这些段 QUIC 回包但 WARP 登录失败，
        # 发出去只会让客户端多一堆永不可用的节点。
        nodes = []
        for server, port in ((x[0], x[1]) for x in candidates):
            bad = bool(bad_prefixes) and server.startswith(bad_prefixes)
            nodes.append(dict(
                server=server, port=port, family=family(server), ok=False,
                latencyMs=None, method="跳过", tier="quic_only" if bad else "unverified",
                error=None, unroutable=False, verified=False, knownBad=bad,
                kept=not bad,
                reason="已知回包但隧道握手失败段（endpoints.json）" if bad else "跳过测速"))
        results = nodes
        v6_unroutable = False
    else:
        has_ipv6 = include_v6 and host_has_ipv6(ep, args.transport)
        print("Runner IPv6 出口:", "有" if has_ipv6 else "无")
        v4_nodes = [c for c in candidates if family(c[0]) == "v4"]
        v6_nodes = [c for c in candidates if family(c[0]) == "v6"]
        results = probe_all(v4_nodes + (v6_nodes if has_ipv6 else []), args.timeout)
        if not has_ipv6:
            results += [dict(server=s, port=p, family="v6", ok=False, latencyMs=None,
                             method="跳过", tier="unverified", error="Runner 无 IPv6 出口",
                             unroutable=True) for s, p in ((x[0], x[1]) for x in v6_nodes)]
        nodes, v6_unroutable = classify(results, args.max_latency, has_ipv6, ep)

    # 验证结果必须在两种生成模式下都合并；只探测不验证时保持原判定。
    if verification:
        nodes, tunnel["passed"], tunnel["failed"] = apply_verification(
            nodes, verification, args.max_latency)
        tunnel["skipped"] = int(verification.get("skipped") or 0)

    network_by_pair = {(item[0], item[1]): (item[2] if len(item) > 2 else "h3")
                       for item in candidates}
    for node in nodes:
        node["network"] = network_by_pair.get((node["server"], node["port"]), "h3")

    kept = [(n["server"], n["port"], n.get("network", "h3"))
            for n in nodes if n["kept"]]
    if not kept and verification and tunnel.get("failed"):
        raise SystemExit("没有通过真实隧道验证的节点，拒绝发布")
    if kept:
        selected = kept
    else:
        # 一个都没留下时必须二选一：发空订阅（客户端直接没节点）或回退发全部候选。
        # 这里选后者保住可用性，但必须在日志和 health.json 里说清楚“这批没被筛选过”。
        selected = candidates
        print("警告：所有端点都被筛选剔除，为避免空订阅，本次回退发布全部候选（未按延迟/验证筛选）",
              file=sys.stderr)
    keep_set = {(item[0], item[1]) for item in selected}
    for node in nodes:
        if (node["server"], node["port"]) in keep_set:
            latency = node.get("latencyMs")
            prefix = {"tunnel": "隧道已验证", "quic": "QUIC 已验证", "tls": "TLS 可达",
                      "unverified": "未测速"}.get(node.get("tier"), "已验证")
            node["publishedNote"] = ("%s · %sms" % (prefix, latency)) if latency else prefix

    fronts = pick_fronts(selected, args.front_hop)
    yaml_text = render_yaml(template, selected, cfg, snis, args.mtu, chain, include_v6,
                            args.cc, args.test_url,
                            "h3" if args.transport == "both" else args.transport,
                            direct_domains=direct_domains,
                            direct_cidrs=direct_cidrs,
                            fronts=fronts)
    # masque:// 链接无法表达 network: h2；只导出 H3 链接，避免
    # Shadowrocket 把 H2 终点当 H3 连接而全部超时。
    # SNI 必须按「在 selected 中的位置」取，和 YAML 里的取值保持一致；
    # 若按过滤后的链接列表重新编号，同一个节点在 YAML 与链接里会拿到不同 SNI。
    link_items = []
    for i, item in enumerate(selected):
        server, port = item[0], item[1]
        network = item[2] if len(item) > 2 else "h3"
        if network == "h2":
            continue
        link_items.append((server, port, snis[i % len(snis)]))
    links_text = "\n".join(
        masque_link(node_name(s, p), s, p, cfg, sni) for s, p, sni in link_items
    ) + ("\n" if link_items else "")
    health = make_health(results, nodes, len(selected), args.max_latency,
                         v6_unroutable, tunnel, ep, probed=not args.no_probe,
                         snis=snis, test_url=args.test_url)
    if not kept:
        health["hints"].insert(0, "所有端点都被筛选剔除，本次回退发布全部候选节点；它们的延迟与可用性未经验证。")
    health["links"] = len(link_items)
    health["frontHop"] = {"enabled": bool(fronts), "fronts": fronts}
    if fronts:
        health["hints"].append(
            "已启用前置跳：%d 个节点作为跳板，其余节点经「%s」再连端点；"
            "masque:// 链接仍是直连版本（协议无法表达链式）。" % (len(fronts), FRONT_GROUP))
    health["networks"] = {name: sum(1 for item in selected
                                   if (item[2] if len(item) > 2 else "h3") == name)
                          for name in ("h3", "h2") if any(
                              (item[2] if len(item) > 2 else "h3") == name
                              for item in selected)}
    if not kept:
        health["fallback"] = True
    if health["observedColo"]["counts"]:
        print("Runner 落地 colo: " + " / ".join(
            "%s×%d" % item for item in sorted(health["observedColo"]["counts"].items(),
                                              key=lambda kv: (-kv[1], kv[0]))))

    token = args.sub_token or resolve_token(outdir, args.rotate_token,
                                            [os.path.join(ROOT, "configs")])
    with open(os.path.join(outdir, "warp-masque.yaml"), "w", encoding="utf-8") as handle:
        handle.write(yaml_text)
    with open(os.path.join(outdir, "sub-%s.yaml" % token), "w", encoding="utf-8") as handle:
        handle.write(yaml_text)
    with open(os.path.join(outdir, "warp-masque-links.txt"), "w", encoding="utf-8") as handle:
        handle.write(links_text)
    with open(os.path.join(outdir, "health.json"), "w", encoding="utf-8") as handle:
        json.dump(health, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    history_path = os.path.join(outdir, "health-history.json")
    # 只把“真的连不上”的端点记进历史；单纯延迟超阈值的不算失败，
    # 否则一次网络抖动会让节点在后续几次生成里被无谓降权。
    fails = {}
    for node in nodes:
        if node.get("kept") or node.get("verified"):
            continue
        fails["%s:%s" % (node["server"], node["port"])] = 1
    history.insert(0, {"checkedAt": health["checkedAt"], "total": health["total"],
                       "verified": health["verified"], "published": health["published"],
                       "tiers": health["tiers"], "fails": fails})
    write_json(history_path, history[:30])
    write_json(os.path.join(outdir, "subscription.json"), {
        "token": token, "path": "configs/sub-%s.yaml" % token,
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
        "h2Pool": bool(args.h2_pool),
        "transportCounts": {name: sum(1 for item in selected
                                     if (item[2] if len(item) > 2 else "h3") == name)
                            for name in ("h3", "h2")},
        "direct": {"domains": direct_domains, "cidrs": direct_cidrs},
        "frontHop": {"enabled": bool(fronts), "fronts": fronts},
        "registerVia": str(cfg_in.get("register_source") or "unknown"),
        "testUrl": args.test_url, "cc": args.cc,
    }
    write_json(os.path.join(outdir, "meta.json"), meta)
    print("生成 %d 个 MASQUE 节点 -> %s" % (len(selected), outdir))
    if fronts:
        print("前置跳: %d 个（%s）" % (len(fronts), " / ".join(fronts)))
    print("订阅路径: %s" % meta["subscriptionPath"])
    print("输出: warp-masque.yaml / sub-<token>.yaml / warp-masque-links.txt / health.json / health-history.json / meta.json / subscription.json")


if __name__ == "__main__":
    main()
