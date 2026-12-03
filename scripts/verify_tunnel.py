#!/usr/bin/env python3
"""真实隧道握手验证：用 mihomo Alpha 逐节点建立 MASQUE 出站并发起 HTTP 请求。

QUIC Version Negotiation 只能证明 UDP 可达，不能证明可以登录 WARP。
本脚本对每个待发布节点生成一份单节点配置，启动 mihomo，通过 mixed-port
请求测试地址：地址是 cdn-cgi/trace 时要求返回 warp=on / warp=plus，
其它地址要求 2xx，才算「tunnel 已验证」。

Usage:
    python3 scripts/verify_tunnel.py <config.json> <health.json> <out.json> \
        --mihomo /path/to/mihomo [--limit 56] [--workers 4] [--timeout 8]
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import generate as g  # noqa: E402

TEST_URL = "https://www.gstatic.com/generate_204"


def single_node_config(cfg, node, sni, mixed_port, controller_port, mtu, cc="bbr"):
    proxy = {
        "name": "verify", "type": "masque", "server": node["server"],
        "port": node["port"], "private-key": cfg["privateKey"],
        "public-key": cfg["publicKey"], "ip": cfg["ipv4"],
        "uri": "https://cloudflareaccess.com", "mtu": mtu, "udp": True,
        "remote-dns-resolve": True, "sni": sni, "congestion-controller": cc,
    }
    if cfg.get("ipv6"):
        proxy["ipv6"] = cfg["ipv6"]
    if node.get("network") == "h2":
        proxy["network"] = "h2"
    return {
        "mode": "rule", "allow-lan": False,
        "mixed-port": mixed_port, "external-controller": "127.0.0.1:%d" % controller_port,
        "dns": {"enable": True, "ipv6": False, "enhanced-mode": "fake-ip",
                "fake-ip-range": "198.18.0.1/16",
                "default-nameserver": ["223.5.5.5"],
                "nameserver": ["https://223.5.5.5/dns-query"]},
        "proxies": [proxy],
        "proxy-groups": [{"name": "select", "type": "select", "proxies": ["verify"]}],
        "rules": ["MATCH,select"],
    }


def has_ipv6_egress(probe_host="2606:4700:103::2"):
    """本机是否有 IPv6 出口；UDP 或 TCP 任一可达都先尝试验证。"""
    return g.udp_probe(probe_host, 443) or g.tcp_probe(probe_host, 443)


def wait_controller(port, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/version" % port, timeout=1) as res:
                if res.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def default_sni_pool(ep, base):
    """与 generate.py 的默认顺序一致：默认 SNI 在前，端点池候选依次跟上。

    只拿一个 SNI 去验证、却发布轮换后的三个 SNI，验证结论就不代表发布内容。
    """
    candidates = ep.get("sni_candidates") or []
    return [base] + [s for s in candidates if s != base]


def assign_snis(nodes, snis):
    """按节点在发布列表里的位置取 SNI，和 generate.py 的轮换完全一致。

    不能用「本次待验证队列的下标」：Runner 没有 IPv6 时会跳过 v6 节点，
    下标前移，验证用的 SNI 就和订阅里发布的对不上。
    """
    return {(node["server"], node["port"]): snis[index % len(snis)]
            for index, node in enumerate(nodes)}


def wait_port(port, timeout):
    """等 mixed-port 真正开始 accept：controller 就绪不等于代理端口已监听。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def parse_trace(text):
    """把 cdn-cgi/trace 的 key=value 行解析成字典。

    trace 的值里可能再出现 "="（例如 key=abc=def），只切第一个 "="；
    colo 是本次请求落地的 Cloudflare 机房，ip 是出口地址，两者都只对
    「当前这条网络路径」成立，不能当成端点的固定属性。
    """
    data = {}
    for line in (text or "").splitlines():
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key:
            data[key] = value
    return data


def test_proxy(port, timeout, test_url):
    """用 urllib 走 mixed-port（HTTP CONNECT）请求测试 URL。

    若测试地址是 Cloudflare 的 cdn-cgi/trace，则要求响应体出现 warp=on / warp=plus，
    避免「能回包、但其实没走 WARP 隧道」的假阳性；同时把 colo / ip / warp 带回，
    作为「Runner 视角」的诊断信息。其它地址按 2xx 判定，不产出 meta。
    """
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": "http://127.0.0.1:%d" % port,
                                     "https": "http://127.0.0.1:%d" % port})
    )
    started = time.perf_counter()
    try:
        with opener.open(test_url, timeout=timeout) as res:
            if not (200 <= res.status < 400):
                return False, round((time.perf_counter() - started) * 1000), "HTTP %d" % res.status, {}
            if "cdn-cgi/trace" in test_url:
                text = (res.read(4096) or b"").decode("utf-8", "replace")
                trace = parse_trace(text)
                if trace.get("warp") not in ("on", "plus"):
                    return False, None, "trace 未显示 warp=on（可能未走隧道）", {}
                meta = {"warp": trace.get("warp")}
                if trace.get("colo"):
                    meta["colo"] = trace["colo"]
                if trace.get("ip"):
                    meta["exitIp"] = trace["ip"]
                return True, round((time.perf_counter() - started) * 1000), None, meta
            return True, round((time.perf_counter() - started) * 1000), None, {}
    except Exception as exc:
        return False, None, (str(exc)[:100] or type(exc).__name__), {}


def verify_one(index, node, cfg, mihomo, sni, mtu, cc, timeout, test_url, workroot, attempts=2):
    result = {"server": node["server"], "port": node["port"],
              "tier": node.get("tier"), "ok": False, "latencyMs": None, "error": None}
    mixed_port = 18000 + index
    controller_port = 19000 + index
    tmpdir = os.path.join(workroot, "node-%d" % index)
    os.makedirs(tmpdir, exist_ok=True)
    config_path = os.path.join(tmpdir, "config.yaml")
    with open(config_path, "w", encoding="utf-8") as handle:
        json.dump(single_node_config(cfg, node, sni, mixed_port, controller_port, mtu, cc), handle,
                  ensure_ascii=False, indent=2)
    binary = shutil.which(mihomo) or mihomo
    try:
        proc = subprocess.Popen([binary, "-d", tmpdir, "-f", config_path],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        result["error"] = "无法启动 mihomo: " + (str(exc)[:80] or type(exc).__name__)
        return result
    try:
        if not wait_controller(controller_port, timeout):
            result["error"] = "mihomo 启动超时"
            return result
        if not wait_port(mixed_port, timeout):
            result["error"] = "mihomo 代理端口未就绪"
            return result
        # 首次请求常常是 QUIC 握手 + DNS 冷启动，超时或连接被拒时重试再判定失败
        for attempt in range(max(1, attempts)):
            ok, latency, error, meta = test_proxy(mixed_port, timeout, test_url)
            result.update(ok=ok, latencyMs=latency, error=error)
            if ok:
                # 只有在 trace 测试下才有 colo/exitIp；它们是 Runner 网络视角，
                # 只用于排障，不写进订阅。
                result.update({key: value for key, value in meta.items() if value})
                break
            if attempt + 1 < attempts:
                time.sleep(1)
        return result
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    parser = argparse.ArgumentParser(description="mihomo Alpha 真实隧道握手验证")
    parser.add_argument("config", help="usque config.json")
    parser.add_argument("health", help="generate.py 生成的 health.json")
    parser.add_argument("output", help="验证结果 JSON 输出路径")
    parser.add_argument("--mihomo", default="mihomo", help="mihomo Alpha 二进制路径")
    parser.add_argument("--limit", type=int, default=0, help="最多验证 N 个节点（0 = 全部）")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--attempts", type=int, default=2, help="单节点失败重试次数（默认 2）")
    parser.add_argument("--mtu", type=int, default=1280)
    parser.add_argument("--cc", choices=("bbr", "cubic", "reno"), default="bbr",
                        help="拥塞控制算法（要与订阅一致，否则验证的不是同一套参数）")
    parser.add_argument("--sni", default=g.SNI)
    parser.add_argument("--sni-pool", default="", help="逗号分隔的 SNI 候选，按节点轮换")
    parser.add_argument("--test-url", default=TEST_URL)
    args = parser.parse_args()

    if args.timeout <= 0:
        parser.error("--timeout 必须大于 0")
    if not 1 <= args.workers <= 16:
        parser.error("--workers 应在 1-16 之间")
    if args.limit < 0:
        parser.error("--limit 不能为负数")
    if not 1 <= args.attempts <= 5:
        parser.error("--attempts 应在 1-5 之间")
    if not 1200 <= args.mtu <= 1500:
        parser.error("--mtu 应在 1200-1500 之间")

    cfg_in = g.load_config(args.config)
    cfg = {"privateKey": str(cfg_in["private_key"]).strip(),
           "publicKey": g.pem_body(cfg_in["endpoint_pub_key"]),
           "ipv4": str(cfg_in["ipv4"]).strip(), "ipv6": str(cfg_in.get("ipv6") or "")}
    health = g.read_json(args.health, {}) or {}
    nodes = [n for n in health.get("nodes", []) if n.get("kept")]
    if args.limit and args.limit > 0:
        nodes = nodes[:args.limit]
    if not nodes:
        payload = {"verifiedAt": g.utc_stamp(), "method": "mihomo-alpha-live-request",
                   "testUrl": args.test_url, "total": 0, "passed": 0, "skipped": 0,
                   "nodes": [], "note": "health.json 中没有 kept 节点，跳过验证"}
        g.write_json(args.output, payload)
        print("没有待验证节点，跳过隧道验证 -> %s" % args.output)
        return
    if args.sni_pool:
        snis = [s.strip() for s in args.sni_pool.split(",") if s.strip()]
    else:
        snis = default_sni_pool(g.load_endpoints(g.DEFAULT_ENDPOINTS), args.sni)
    snis = [s for s in snis if g.valid_sni(s)]
    if not snis:
        parser.error("--sni / --sni-pool 没有有效域名")

    workroot = tempfile.mkdtemp(prefix="warp-verify-")
    v6_ok = has_ipv6_egress()
    if not v6_ok:
        print("本机没有 IPv6 出口：IPv6 节点标记为跳过（不计失败、不剔除）")
    sni_by_node = assign_snis(nodes, snis)
    pending = [(i, node, sni_by_node[(node["server"], node["port"])]) for i, node in enumerate(nodes)
               if v6_ok or ":" not in node["server"]]
    skipped = [{"server": node["server"], "port": node["port"], "tier": node.get("tier"),
                "ok": None, "skipped": True, "latencyMs": None,
                "error": "本机无 IPv6 出口，未验证"}
               for node in nodes if not (v6_ok or ":" not in node["server"])]
    try:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            results = list(pool.map(
                lambda pair: verify_one(pair[0], pair[1], cfg, args.mihomo,
                                        pair[2], args.mtu, args.cc,
                                        args.timeout, args.test_url, workroot,
                                        args.attempts),
                pending,
            ))
    finally:
        shutil.rmtree(workroot, ignore_errors=True)
    results += skipped

    payload = {"verifiedAt": g.utc_stamp(), "method": "mihomo-alpha-live-request",
               "testUrl": args.test_url, "total": len(results),
               "passed": sum(1 for r in results if r["ok"]),
               "skipped": len(skipped), "nodes": results}
    g.write_json(args.output, payload)
    print("隧道验证: %d/%d 通过，跳过 %d -> %s" %
          (payload["passed"], payload["total"], payload["skipped"], args.output))


if __name__ == "__main__":
    main()
