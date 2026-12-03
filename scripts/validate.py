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
        fail("profile-update-interval 应为 4（小时），以便客户端按 4 小时更新订阅")

    groups = data.get("proxy-groups") or []
    group_names = [g.get("name") for g in groups if isinstance(g, dict)]
    if len(group_names) != len(set(group_names)):
        fail("存在重复的策略组名称")
    for required in ("🚀 节点选择", "♻️ 自动选择", "☑️ 手动切换", "🔄 故障转移", "🐟 漏网之鱼"):
        if required not in group_names:
            fail("缺少策略组 %s" % required)
    if not any(str(g.get("name", "")).startswith("入口 ") for g in groups if isinstance(g, dict)):
        fail("缺少按入口 IP 分层的 url-test 组")
    chain_group = next((g for g in groups if isinstance(g, dict)
                        and g.get("name") == "链式出口"), None)
    chain_members = set((chain_group or {}).get("proxies") or [])

    proxies = data.get("proxies") or []
    if not isinstance(proxies, list) or not proxies or len(proxies) > 500:
        fail("proxies 数量异常（应为 1-500）")
    names = [p.get("name") for p in proxies if isinstance(p, dict)]
    if len(names) != len(set(names)):
        fail("存在重复的节点名称")
    masque_names = []
    for proxy in proxies:
        name = proxy.get("name")
        ptype = proxy.get("type")
        if ptype == "masque":
            for key in ("server", "port", "private-key", "public-key", "ip", "dns", "sni"):
                if not proxy.get(key):
                    fail("节点 %s 缺少 %s" % (name, key))
            if proxy.get("network") not in (None, "h3", "h2"):
                fail("节点 %s 的 network 只能是 h3/h2" % name)
            masque_names.append(name)
            continue
        # 只允许二级代理（http/socks5），且必须挂在 链式出口 组里
        if ptype not in ("http", "socks5") or name not in chain_members:
            fail("存在不支持或未挂到 链式出口 的节点: %s (%s)" % (name, ptype))
        for key in ("server", "port"):
            if not proxy.get(key):
                fail("二级代理 %s 缺少 %s" % (name, key))
    if not masque_names:
        fail("没有 masque 节点")
    for member in chain_members:
        if member not in set(names) and member not in BUILTIN:
            fail("链式出口 引用了不存在的节点: %s" % member)

    allowed = set(names) | set(group_names) | BUILTIN
    referenced_groups = set()
    for group in groups:
        if not isinstance(group, dict):
            continue
        for proxy in group.get("proxies") or []:
            if proxy in group_names:
                referenced_groups.add(proxy)
            if proxy not in allowed:
                fail("策略组 %s 引用了不存在的节点/组: %s" % (group.get("name"), proxy))
    for proxy in proxies:
        dialer = proxy.get("dialer-proxy")
        if dialer:
            if dialer not in group_names:
                fail("节点 %s 的 dialer-proxy 指向不存在的策略组: %s" % (proxy.get("name"), dialer))
            referenced_groups.add(dialer)
    # 前置跳/链式出口的成员不能再反过来通过同一个组拨号，否则 mihomo 递归建链。
    group_members = {g.get("name"): set(g.get("proxies") or [])
                     for g in groups if isinstance(g, dict)}
    for proxy in proxies:
        dialer = proxy.get("dialer-proxy")
        name = proxy.get("name")
        if dialer and name in group_members.get(dialer, set()):
            fail("节点 %s 通过自己所在的策略组 %s 拨号，会形成自环" % (name, dialer))

    provider_names = set((data.get("rule-providers") or {}).keys())
    used_providers = set()
    for rule in data.get("rules") or []:
        if not isinstance(rule, str):
            fail("rules 中存在非字符串条目")
        match = re.match(r"RULE-SET,([^,]+),", rule)
        if match:
            if match.group(1) not in provider_names:
                fail("规则引用了不存在的 rule-provider: %s" % match.group(1))
            used_providers.add(match.group(1))
        parts = [p.strip() for p in rule.split(",")]
        if parts and parts[-1] == "no-resolve":
            parts.pop()
        if len(parts) >= 2 and parts[-1] not in allowed:
            fail("规则 %s 指向不存在的策略组" % rule)
        if len(parts) >= 2 and parts[-1] in group_names:
            referenced_groups.add(parts[-1])
    unused = [name for name in group_names if name not in referenced_groups]
    if unused:
        fail("存在未被任何规则或策略组引用的策略组: " + ", ".join(unused))
    unused = sorted(provider_names - used_providers)
    if unused:
        fail("存在未被规则引用的 rule-provider: " + ", ".join(unused))
    return len(masque_names), len(group_names)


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
