#!/usr/bin/env python3
"""校验生成的 Mihomo MASQUE 订阅：结构 + 策略组引用完整性。"""
import re
import sys

import yaml

REQUIRED = ("proxies", "proxy-groups", "rules", "rule-providers", "dns")
BUILTIN = {"DIRECT", "REJECT", "REJECT-DROP", "PASS"}


def fail(message):
    raise SystemExit("校验失败: " + message)


def check(data):
    for key in REQUIRED:
        if key not in data:
            fail("缺少字段 %s" % key)
    if data.get("allow-lan") is not False:
        fail("allow-lan 必须为 false")
    if data.get("profile-update-interval") != 4:
        fail("profile-update-interval 应为 4（小时），以便客户端按月更新订阅")

    proxies = data.get("proxies") or []
    if not isinstance(proxies, list) or not proxies or len(proxies) > 500:
        fail("proxies 数量异常（应为 1-500）")
    names = [p.get("name") for p in proxies if isinstance(p, dict)]
    if len(names) != len(set(names)):
        fail("存在重复的节点名称")
    for proxy in proxies:
        if proxy.get("type") != "masque":
            fail("存在非 masque 节点: %s" % proxy.get("name"))
        for key in ("server", "port", "private-key", "public-key", "ip", "dns", "sni"):
            if not proxy.get(key):
                fail("节点 %s 缺少 %s" % (proxy.get("name"), key))

    groups = data.get("proxy-groups") or []
    group_names = [g.get("name") for g in groups if isinstance(g, dict)]
    if len(group_names) != len(set(group_names)):
        fail("存在重复的策略组名称")
    for required in ("🚀 节点选择", "♻️ 自动选择", "☑️ 手动切换", "🔄 故障转移", "🐟 漏网之鱼"):
        if required not in group_names:
            fail("缺少策略组 %s" % required)
    if not any(str(g.get("name", "")).startswith("入口 ") for g in groups if isinstance(g, dict)):
        fail("缺少按入口 IP 分层的 url-test 组")
    allowed = set(names) | set(group_names) | BUILTIN
    for group in groups:
        if not isinstance(group, dict):
            continue
        for proxy in group.get("proxies") or []:
            if proxy not in allowed:
                # 链式出口组里的二级代理 URL 不是本地节点，允许 http/socks 协议串
                if group.get("name") == "链式出口" and re.match(r"^(http|https|socks5|socks5h)://", str(proxy)):
                    continue
                fail("策略组 %s 引用了不存在的节点/组: %s" % (group.get("name"), proxy))

    provider_names = set((data.get("rule-providers") or {}).keys())
    for rule in data.get("rules") or []:
        if not isinstance(rule, str):
            fail("rules 中存在非字符串条目")
        match = re.match(r"RULE-SET,([^,]+),", rule)
        if match and match.group(1) not in provider_names:
            fail("规则引用了不存在的 rule-provider: %s" % match.group(1))
        parts = [p.strip() for p in rule.split(",")]
        if parts and parts[-1] == "no-resolve":
            parts.pop()
        if len(parts) >= 2 and parts[-1] not in allowed:
            fail("规则 %s 指向不存在的策略组" % rule)
    return len(proxies), len(group_names)


def main():
    if len(sys.argv) != 2:
        raise SystemExit("用法: python3 validate.py <subscription.yaml>")
    with open(sys.argv[1], "r", encoding="utf-8") as handle:
        raw = handle.read()
    if re.search(r"__[A-Z_0-9]+__", raw):
        fail("存在未替换的模板占位符")
    try:
        data = yaml.safe_load(raw)
    except Exception as exc:
        fail("YAML 解析错误: %s" % exc)
    if not isinstance(data, dict):
        fail("根节点必须是映射")
    proxy_count, group_count = check(data)
    print("校验通过: %d 个 MASQUE 节点，%d 个策略组，引用完整" % (proxy_count, group_count))


if __name__ == "__main__":
    main()
