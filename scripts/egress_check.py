#!/usr/bin/env python3
"""逐节点检测 WARP 真实出口并导出 JSON / CSV 报告。

需要本机已运行 mihomo（Alpha 内核）并加载本项目生成的订阅。
通过 external-controller 切换「☑️ 手动切换」组里的节点，
再经 mixed-port 查询出口 IP / 地区 / Cloudflare PoP 与 ChatGPT 可达性。

Usage:
    python3 scripts/egress_check.py <subscription.yaml> <out-prefix> \
        [--controller http://127.0.0.1:9090] [--proxy http://127.0.0.1:7890] \
        [--limit 24] [--timeout 6]
"""
import argparse
import csv
import json
import re
import time
import urllib.parse
import urllib.request

import yaml

TRACE_URL = "https://cloudflare.com/cdn-cgi/trace"
CHATGPT_URL = "https://chatgpt.com/"


def opener_for(proxy_url):
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    )


def controller_request(base, path, method="GET", payload=None, secret=""):
    url = base.rstrip("/") + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = "Bearer " + secret
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as res:
        return json.loads(res.read().decode("utf-8") or "{}")


def select_node(base, group, node, secret=""):
    name = urllib.parse.quote(group, safe="")
    return controller_request(base, "/proxies/%s" % name, "PUT", {"name": node}, secret)


def probe_exit(opener, timeout):
    start = time.perf_counter()
    try:
        with opener.open(TRACE_URL, timeout=timeout) as res:
            body = res.read().decode("utf-8", "replace")
            fields = dict(line.split("=", 1) for line in body.strip().splitlines() if "=" in line)
            return {
                "ip": fields.get("ip"), "loc": fields.get("loc"),
                "colo": fields.get("colo"), "isp": fields.get("isp"),
                "latencyMs": round((time.perf_counter() - start) * 1000),
            }, None
    except Exception as exc:
        return None, str(exc)[:100]


def probe_chatgpt(opener, timeout):
    try:
        with opener.open(CHATGPT_URL, timeout=timeout) as res:
            return 200 <= res.status < 400
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser(description="WARP MASQUE 出口检测")
    parser.add_argument("config", help="项目生成的 warp-masque.yaml")
    parser.add_argument("prefix", help="输出文件前缀")
    parser.add_argument("--controller", default="http://127.0.0.1:9090")
    parser.add_argument("--proxy", default="http://127.0.0.1:7890")
    parser.add_argument("--secret", default="", help="mihomo external-controller secret")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=6.0)
    args = parser.parse_args()

    with open(args.config, "r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    names = [p.get("name") for p in data.get("proxies", []) if p.get("type") == "masque"]
    if args.limit and args.limit > 0:
        names = names[:args.limit]
    if not names:
        raise SystemExit("配置中没有 MASQUE 节点")
    opener = opener_for(args.proxy)
    results = []
    for i, name in enumerate(names, 1):
        row = {"node": name}
        try:
            select_node(args.controller, "☑️ 手动切换", name, args.secret)
            time.sleep(0.4)
            info, error = probe_exit(opener, args.timeout)
            if info:
                row.update(info)
                row["chatgptOk"] = probe_chatgpt(opener, args.timeout)
                row["error"] = None
            else:
                row.update(error=error, chatgptOk=False)
        except Exception as exc:
            row.update(error=str(exc)[:100], chatgptOk=False)
        print("[%d/%d] %s -> %s %s" % (i, len(names), name, row.get("ip") or "-", row.get("colo") or "-"))
        results.append(row)

    json_path = args.prefix + ".json"
    csv_path = args.prefix + ".csv"
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump({"checkedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "note": "出口由 Cloudflare 任播决定；这里是从现有节点中挑选，不能强制指定国家。",
                   "nodes": results}, handle, ensure_ascii=False, indent=2)
    fields = ["node", "ip", "loc", "colo", "isp", "latencyMs", "chatgptOk", "error"]
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)
    print("报告已写出: %s / %s" % (json_path, csv_path))


if __name__ == "__main__":
    main()
