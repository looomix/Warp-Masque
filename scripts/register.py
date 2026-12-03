#!/usr/bin/env python3
"""Cloudflare 429 时的降级注册：用浏览器风格注册端点换一份 MASQUE 账号。

usque 走官方 API（api.cloudflareclient.com），被限流时只能整条工作流失败。
这里改成请求一个浏览器端注册服务（它背后仍是官方注册流程），拿到
private_key / endpoint_pub_key / ipv4 / ipv6 后写成 usque config.json 同构文件，
后续 generate.py 不区分来源。

注意：第三方注册端点会看到生成的私钥。只在信任该端点、且官方 API 确实
429 时使用；不信任就关掉工作流的 fallback_register 开关。

Usage:
    python3 scripts/register.py <config.json> [--url https://...] [--timeout 20]
"""
import argparse
import base64
import ipaddress
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import generate as g  # noqa: E402

DEFAULT_URL = "https://usque-register-server.pages.dev/0906?raw=true"
BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "*/*",
    "Origin": "https://m2c.pages.dev",
    "Referer": "https://m2c.pages.dev/",
}


def b64_bytes(value, label):
    """解 base64（允许换行），返回原始字节；失败直接退出。"""
    text = "".join(str(value or "").split())
    if not text:
        raise SystemExit("降级注册返回的 %s 为空" % label)
    try:
        return base64.b64decode(text, validate=True)
    except (ValueError, TypeError):
        raise SystemExit("降级注册返回的 %s 不是合法 base64" % label)


def normalize(payload):
    """把浏览器端点返回的 JSON 规范化成 usque config.json 结构。"""
    if not isinstance(payload, dict):
        raise SystemExit("降级注册返回的不是 JSON 对象")
    if payload.get("success") is not True:
        raise SystemExit("降级注册失败: " + str(payload.get("message") or "success=false"))
    content = payload.get("content")
    if not isinstance(content, dict):
        raise SystemExit("降级注册返回缺少 content")

    private_key = str(content.get("private_key") or "").strip()
    der = b64_bytes(private_key, "private_key")
    # SEC1 EC 私钥是 DER SEQUENCE，长度至少 100 字节；mihomo 只认这一种格式。
    if der[0] != 0x30 or len(der) < 100:
        raise SystemExit("降级注册返回的 private_key 不是 SEC1 EC 私钥")

    endpoint_pub_key = str(content.get("endpoint_pub_key") or "").strip()
    pub_body = g.pem_body(endpoint_pub_key)
    b64_bytes(pub_body, "endpoint_pub_key")

    try:
        ipv4 = str(ipaddress.IPv4Address(str(content.get("ipv4") or "").strip()))
    except ValueError:
        raise SystemExit("降级注册返回的 ipv4 无效: " + str(content.get("ipv4")))
    ipv6 = ""
    if content.get("ipv6"):
        try:
            ipv6 = str(ipaddress.IPv6Address(str(content["ipv6"]).strip()))
        except ValueError:
            raise SystemExit("降级注册返回的 ipv6 无效: " + str(content.get("ipv6")))

    return {
        "private_key": private_key,
        "endpoint_pub_key": endpoint_pub_key,
        "ipv4": ipv4,
        "ipv6": ipv6,
        "register_source": "fallback",
        "registeredAt": g.utc_stamp(),
    }


def fetch(url, timeout):
    request = urllib.request.Request(url, headers=BROWSER_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(1 << 20)
    except urllib.error.HTTPError as exc:
        raise SystemExit("降级注册请求失败: HTTP %s" % exc.code)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit("降级注册请求失败: %s" % exc)
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        raise SystemExit("降级注册返回的不是合法 JSON")


def main():
    parser = argparse.ArgumentParser(description="Cloudflare 429 时的降级注册")
    parser.add_argument("output", help="写出的 config.json 路径")
    parser.add_argument("--url", default=DEFAULT_URL, help="浏览器风格注册端点")
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout 必须大于 0")

    config = normalize(fetch(args.url, args.timeout))
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print("降级注册成功（%s）：ipv4 = %s" % (args.url, config["ipv4"]))


if __name__ == "__main__":
    main()
