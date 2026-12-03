"""生成逻辑回归测试：python3 -m pytest tests -q"""
import json
import os
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import generate as g  # noqa: E402
import validate as v  # noqa: E402


@pytest.fixture
def ep():
    return g.load_endpoints(os.path.join(ROOT, "configs", "endpoints.json"))


@pytest.fixture
def cfg():
    return {"privateKey": "PRIVATE", "publicKey": "PUBLIC",
            "ipv4": "172.16.0.2", "ipv6": "2606:4700:110::1"}


def test_endpoints_single_source(ep):
    assert ep["v4"] and ep["ports"]
    assert 443 in ep["ports"]
    assert ep["known_bad_segments"]


def test_candidate_count_and_dedup(ep):
    all_nodes = g.build_candidates(ep, count=0)
    assert len(all_nodes) == len(ep["v4"] + ep["v6"]) * len(ep["ports"])
    assert len(set(all_nodes)) == len(all_nodes)
    small = g.build_candidates(ep, count=13)
    assert len(small) == 13
    assert len(set(small)) == 13
    assert all(n in all_nodes for n in small)


def test_h2_pool(ep):
    nodes = g.build_candidates(ep, transport="h2", h2_pool=True, count=0)
    assert any(n[1] == 2053 for n in nodes)


def test_h2_without_pool_still_uses_tls_ports(ep):
    """H2 走 TCP/TLS，未开扩展池也不能退回 H3 的 UDP 端口。"""
    nodes = g.build_candidates(ep, transport="h2", h2_pool=False, count=0)
    assert all(n[1] in ep["h2_ports"] for n in nodes)
    assert len(nodes) == len(ep["v4"] + ep["v6"]) * len(ep["h2_ports"])


def test_probe_h2_uses_tls_only(monkeypatch):
    def boom(*args, **_kwargs):
        raise AssertionError("H2 不应发送 QUIC 探测")
    monkeypatch.setattr(g, "probe_quic", boom)
    monkeypatch.setattr(g, "probe_tls", lambda *args, **_kwargs: (12, None))
    result = g.probe("1.2.3.4", 2053, 1, network="h2")
    assert result["ok"] is True
    assert result["method"] == "tls"
    assert result["tier"] == "tls"


def test_h2_only_has_no_masque_links(tmp_path, monkeypatch):
    """masque:// 无法表达 network: h2，H2-only 不应输出误导性的 H3 链接。"""
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "private_key": "PRIVATE",
        "endpoint_pub_key": "-----BEGIN PUBLIC KEY-----\nPUBLIC\n-----END PUBLIC KEY-----",
        "ipv4": "172.16.0.2", "ipv6": "2606:4700:110::1",
    }), encoding="utf-8")
    outdir = tmp_path / "dist"
    monkeypatch.setattr(sys, "argv", [
        "generate.py", str(cfg_path), str(outdir),
        "--no-probe", "--transport", "h2", "--count", "1",
        "--sub-token", "a" * 32,
    ])
    g.main()
    assert (outdir / "warp-masque-links.txt").read_text(encoding="utf-8").strip() == ""
    health = g.read_json(str(outdir / "health.json"), {})
    assert health["links"] == 0


def test_custom_endpoint(ep):
    nodes = g.build_candidates(ep, custom=["1.2.3.4"], count=0)
    assert ("1.2.3.4", 443) in nodes


def test_known_bad_demoted(ep):
    raw = [{"server": "162.159.194.1", "port": 443, "family": "v4", "ok": True,
            "latencyMs": 10, "method": "quic", "tier": "quic", "error": None,
            "unroutable": False}]
    nodes, _ = g.classify(raw, 1200, True, ep)
    assert nodes[0]["kept"] is False
    assert nodes[0]["tier"] == "quic_only"


def test_quic_tier(raw=None):
    result = {"server": "162.159.198.1", "port": 443, "family": "v4", "ok": True,
              "latencyMs": 42, "method": "quic", "tier": "quic", "error": None,
              "unroutable": False}
    ep = g.load_endpoints(os.path.join(ROOT, "configs", "endpoints.json"))
    nodes, _ = g.classify([result], 1200, True, ep)
    assert nodes[0]["tier"] == "quic"
    assert nodes[0]["kept"] is True


def test_verification_applied(ep):
    nodes = [{"server": "162.159.198.1", "port": 443, "tier": "quic", "kept": True,
              "verified": True, "latencyMs": 80}]
    verification = {"nodes": [{"server": "162.159.198.1", "port": 443,
                               "ok": False, "error": "login failed"}]}
    result, passed, failed = g.apply_verification(nodes, verification)
    assert (passed, failed) == (0, 1)
    assert result[0]["kept"] is False
    assert result[0]["tier"] == "tunnel_failed"


def test_verification_overrides_known_bad(ep):
    raw = [{"server": "162.159.194.1", "port": 443, "family": "v4", "ok": True,
            "latencyMs": 900, "method": "quic", "tier": "quic", "error": None,
            "unroutable": False}]
    nodes, _ = g.classify(raw, 1200, True, ep)
    assert nodes[0]["kept"] is False
    verification = {"nodes": [{"server": "162.159.194.1", "port": 443,
                               "ok": True, "latencyMs": 120}]}
    result, passed, failed = g.apply_verification(nodes, verification, 1200)
    assert (passed, failed) == (1, 0)
    assert result[0]["kept"] is True
    assert result[0]["tier"] == "tunnel"
    assert result[0]["reason"] is None


def test_full_pool_is_56(ep):
    """默认（count=0）必须覆盖端点池全部组合：8 入口 × 7 端口 = 56。"""
    nodes = g.build_candidates(ep, count=0)
    assert len(nodes) == 56
    assert len({n for n in nodes}) == 56


def test_verification_skipped_keeps_node(ep):
    """Runner 无 IPv6 出口时 v6 节点应跳过而不是被剔除。"""
    nodes = [{"server": "2606:4700:103::1", "port": 443, "tier": "quic_only",
              "kept": True, "verified": False, "latencyMs": None,
              "reason": "Runner 无 IPv6 出口"}]
    verification = {"nodes": [{"server": "2606:4700:103::1", "port": 443,
                               "ok": None, "skipped": True,
                               "error": "本机无 IPv6 出口，未验证"}]}
    result, passed, failed = g.apply_verification(nodes, verification)
    assert (passed, failed) == (0, 0)
    assert result[0]["kept"] is True
    assert result[0]["tier"] == "quic_only"


def test_cc_option(cfg):
    block = g.proxy_block("n", "1.2.3.4", 443, cfg, "sni.example", 1280, None, "cubic")
    assert "congestion-controller: cubic" in block


def test_network_h2_written(cfg):
    h3 = g.proxy_block("n", "1.2.3.4", 443, cfg, "sni.example", 1280, None, "bbr", "h3")
    h2 = g.proxy_block("n", "1.2.3.4", 443, cfg, "sni.example", 1280, None, "bbr", "h2")
    assert "network: h2" not in h3
    assert "network: h2" in h2


def test_proxy_block_ipv6_quoted(cfg):
    block = g.proxy_block("n", "2606:4700:103::1", 443, cfg, "sni.example", 1280, None)
    assert "server: \"2606:4700:103::1\"" in block
    assert "dialer-proxy" not in block
    chained = g.proxy_block("n", "1.2.3.4", 443, cfg, "sni.example", 1280, "链式出口")
    assert "dialer-proxy: 链式出口" in chained


def test_masque_link_shadowrocket_params(cfg):
    link = g.masque_link("n", "1.2.3.4", 443, cfg, "sni.example")
    assert "cc=&" in link
    assert "dns=1.1.1.1%2C%208.8.8.8" not in link  # 逗号不转义
    assert "dns=1.1.1.1,%208.8.8.8" in link
    assert "flag=CDN" in link
    assert "masque://[2606" not in link


def test_groups_layered(cfg):
    names = ["a", "b", "c"]
    by_server = {"1.1.1.1": ["a", "b"], "2.2.2.2": ["c"]}
    groups = g.build_groups(names, by_server, [])
    assert 'name: "入口 1.1.1.1 最快端口"' in groups
    assert "type: url-test" in groups
    assert "lazy: true" in groups
    assert "♻️ 自动选择" in groups


def test_rules_reference_complete():
    block = g.build_rules()
    data = yaml.safe_load("rule-providers:\n" + block.split("rule-providers:\n", 1)[1])
    providers = set(data["rule-providers"])
    for rule in data["rules"]:
        if rule.startswith("RULE-SET,"):
            assert rule.split(",")[1] in providers


def test_render_and_validate(cfg):
    template = g.read_text(os.path.join(ROOT, "configs", "base-template.yaml"))
    selected = [("162.159.198.1", 443), ("2606:4700:103::1", 500)]
    text = g.render_yaml(template, selected, cfg, ["www.cloudflareaccess.com"], 1280, [], True)
    assert "__PROXIES__" not in text
    assert "__IPV6__" not in text
    count, groups = v.check(yaml.safe_load(text))
    assert count == 2 and groups > 5


def test_token_rotation(tmp_path):
    g.write_json(str(tmp_path / "subscription.json"), {"token": "a" * 32})
    assert g.resolve_token(str(tmp_path), False) == "a" * 32
    rotated = g.resolve_token(str(tmp_path), True)
    assert rotated != "a" * 32
    assert len(rotated) == 32


def test_token_reused_across_runs(tmp_path):
    """CI 的 dist/ 每次是空的，token 必须从已发布的 configs/ 继承，订阅地址不能变。"""
    outdir = tmp_path / "dist"
    published = tmp_path / "configs"
    outdir.mkdir()
    published.mkdir()
    g.write_json(str(published / "subscription.json"), {"token": "b" * 32})
    assert g.resolve_token(str(outdir), False, [str(published)]) == "b" * 32
    assert g.resolve_token(str(outdir), True, [str(published)]) != "b" * 32


def test_count_spreads_across_entries(ep):
    """限量节点时应在入口之间轮转，避免某个 IP 占满全部名额。"""
    nodes = g.build_candidates(ep, count=10)
    assert len(nodes) == 10
    assert len({n[0] for n in nodes}) >= 5


def test_health_skipped_when_no_probe(ep):
    nodes = [{"server": "162.159.198.1", "port": 443, "family": "v4", "ok": False,
              "latencyMs": None, "method": "跳过", "tier": "unverified",
              "error": None, "unroutable": False, "verified": False,
              "kept": True, "reason": "跳过测速"}]
    health = g.make_health(nodes, nodes, 1, 1200, False, {"enabled": False}, ep,
                           probed=False)
    assert health["skipped"] is True
    assert not any("全部无响应" in hint for hint in health["hints"])


def test_validate_rejects_unused_group(cfg):
    template = g.read_text(os.path.join(ROOT, "configs", "base-template.yaml"))
    selected = [("162.159.198.1", 443)]
    data = yaml.safe_load(g.render_yaml(template, selected, cfg,
                                        ["www.cloudflareaccess.com"], 1280, [], True))
    data["proxy-groups"].append({"name": "🍃 应用净化", "type": "select",
                                 "proxies": ["REJECT"]})
    with pytest.raises(SystemExit):
        v.check(data)


def test_chain_proxy_is_real_node(cfg):
    """二级代理必须先定义成 proxy，策略组不能直接引用 URL。"""
    template = g.read_text(os.path.join(ROOT, "configs", "base-template.yaml"))
    text = g.render_yaml(template, [("162.159.198.1", 443)], cfg,
                         ["www.cloudflareaccess.com"], 1280,
                         ["socks5://user:pass@127.0.0.1:1080"], True)
    data = yaml.safe_load(text)
    chain = [p for p in data["proxies"] if p["type"] == "socks5"]
    assert chain and chain[0]["server"] == "127.0.0.1"
    assert chain[0]["port"] == 1080
    assert chain[0]["username"] == "user"
    group = next(x for x in data["proxy-groups"] if x["name"] == "链式出口")
    assert "链式出口 1" in group["proxies"]
    count, _ = v.check(data)
    assert count == 1


def test_h2_pool_expanded(ep):
    nodes = g.build_candidates(ep, transport="h2", h2_pool=True, count=0)
    assert ("162.159.198.3", 443, "h2") in nodes
    assert all(len(n) == 3 and n[2] == "h2" for n in nodes)


def test_both_transport(ep):
    nodes = g.build_candidates(ep, transport="both", h2_pool=True, count=0)
    h3 = [n for n in nodes if len(n) == 2]
    h2 = [n for n in nodes if len(n) == 3 and n[2] == "h2"]
    assert h3 and h2
    assert len(nodes) == len(h3) + len(h2)
    assert not ({(n[0], n[1]) for n in h3} & {(n[0], n[1]) for n in h2})
    assert all(n[2] == "h2" for n in h2)


def test_render_both_writes_h2(cfg):
    template = g.read_text(os.path.join(ROOT, "configs", "base-template.yaml"))
    selected = [("162.159.198.1", 443), ("162.159.198.3", 2053, "h2")]
    text = g.render_yaml(template, selected, cfg,
                         ["www.cloudflareaccess.com"], 1280, [], True,
                         network="h3")
    data = yaml.safe_load(text)
    masque = [p for p in data["proxies"] if p["type"] == "masque"]
    assert masque[0]["name"].startswith("WARP |")
    assert masque[1]["name"].startswith("WARP H2 |")
    assert "network" not in masque[0]
    assert masque[1]["network"] == "h2"
    count, _ = v.check(data)
    assert count == 2


def test_verify_h2_network(cfg):
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import verify_tunnel as vt
    node = {"server": "162.159.198.3", "port": 2053, "network": "h2"}
    data = vt.single_node_config(cfg, node, "www.cloudflareaccess.com", 18000, 19000, 1280)
    assert data["proxies"][0]["network"] == "h2"


def test_no_probe_still_merges_verification(tmp_path, monkeypatch):
    """probe=false + verify=true 时，第二轮必须真正应用验证结果。"""
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "private_key": "PRIVATE",
        "endpoint_pub_key": "-----BEGIN PUBLIC KEY-----\nPUBLIC\n-----END PUBLIC KEY-----",
        "ipv4": "172.16.0.2", "ipv6": "2606:4700:110::1",
    }), encoding="utf-8")
    verification = tmp_path / "verification.json"
    verification.write_text(json.dumps({"nodes": [
        {"server": "162.159.198.1", "port": 443, "ok": True, "latencyMs": 40},
    ]}), encoding="utf-8")
    outdir = tmp_path / "dist"
    monkeypatch.setattr(sys, "argv", [
        "generate.py", str(cfg_path), str(outdir),
        "--no-probe", "--count", "1", "--verification-file", str(verification),
        "--sub-token", "c" * 32,
    ])
    g.main()
    health = g.read_json(str(outdir / "health.json"), {})
    assert health["tunnel"]["enabled"] is True
    assert health["tunnel"]["passed"] == 1
    assert health["verified"] == 1
    assert health["nodes"][0]["tier"] == "tunnel"


def test_all_tunnel_failures_are_not_published(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "private_key": "PRIVATE",
        "endpoint_pub_key": "-----BEGIN PUBLIC KEY-----\nPUBLIC\n-----END PUBLIC KEY-----",
        "ipv4": "172.16.0.2", "ipv6": "2606:4700:110::1",
    }), encoding="utf-8")
    verification = tmp_path / "verification.json"
    verification.write_text(json.dumps({"nodes": [
        {"server": "162.159.198.1", "port": 443, "ok": False, "error": "login failed"},
    ]}), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "generate.py", str(cfg_path), str(tmp_path / "dist"),
        "--no-probe", "--count", "1", "--verification-file", str(verification),
    ])
    with pytest.raises(SystemExit):
        g.main()


def test_host_has_ipv6_empty_pool(ep):
    empty = dict(ep)
    empty["v6"] = []
    assert g.host_has_ipv6(empty) is False


def test_invalid_verification_payload(ep):
    nodes = [{"server": "1.2.3.4", "port": 443, "tier": "quic", "kept": True,
              "verified": True, "latencyMs": 10}]
    with pytest.raises(SystemExit):
        g.apply_verification(nodes, {"nodes": "not-a-list"})


def test_invalid_sni_rejected():
    assert g.valid_sni("www.cloudflareaccess.com")
    assert not g.valid_sni("bad sni")
    assert not g.valid_sni("")
def test_parse_direct_inputs():
    assert g.parse_direct_domains("*.Intranet.Example.com, nas.local, nas.local") == [
        "intranet.example.com", "nas.local"]
    assert g.parse_direct_cidrs("10.0.0.0/8,192.168.1.1,fd00::/8") == [
        "10.0.0.0/8", "192.168.1.1/32", "fd00::/8"]
    with pytest.raises(SystemExit):
        g.parse_direct_domains("http://example.com")
    with pytest.raises(SystemExit):
        g.parse_direct_cidrs("10.0.0.0/33")


def test_direct_rules_come_first():
    block = g.build_rules(["intranet.example.com"], ["10.0.0.0/8", "fd00::/8"])
    rules = block.split("rules:\n", 1)[1].splitlines()
    assert rules[0] == "  - DOMAIN-SUFFIX,intranet.example.com,🎯 全球直连"
    assert rules[1] == "  - IP-CIDR,10.0.0.0/8,🎯 全球直连,no-resolve"
    assert rules[2] == "  - IP-CIDR6,fd00::/8,🎯 全球直连,no-resolve"


def test_render_direct_dns_and_rules(cfg):
    template = g.read_text(os.path.join(ROOT, "configs", "base-template.yaml"))
    text = g.render_yaml(template, [("162.159.198.1", 443)], cfg,
                         ["www.cloudflareaccess.com"], 1280, [], True,
                         direct_domains=["intranet.example.com"],
                         direct_cidrs=["10.0.0.0/8"])
    assert "__CUSTOM_DNS__" not in text
    data = yaml.safe_load(text)
    assert data["rules"][0] == "DOMAIN-SUFFIX,intranet.example.com,🎯 全球直连"
    assert data["rules"][1] == "IP-CIDR,10.0.0.0/8,🎯 全球直连,no-resolve"
    assert "intranet.example.com" in data["dns"]["nameserver-policy"]
    assert "+.intranet.example.com" in data["dns"]["nameserver-policy"]
    count, _ = v.check(data)
    assert count == 1


def test_direct_default_has_no_extra_rules():
    block = g.build_rules()
    assert "DOMAIN-SUFFIX,intranet.example.com" not in block
    assert "IP-CIDR,10.0.0.0/8" not in block


def test_front_hop_wires_dialer(cfg):
    """前置跳只加在非跳板节点上，且跳板组被 dialer-proxy 引用。"""
    template = g.read_text(os.path.join(ROOT, "configs", "base-template.yaml"))
    selected = [("162.159.198.1", 443), ("162.159.198.2", 443), ("162.159.199.1", 443)]
    fronts = g.pick_fronts(selected, 1)
    text = g.render_yaml(template, selected, cfg, ["www.cloudflareaccess.com"], 1280, [],
                         True, fronts=fronts)
    data = yaml.safe_load(text)
    masque = [p for p in data["proxies"] if p["type"] == "masque"]
    front = next(p for p in masque if p["name"] == fronts[0])
    assert "dialer-proxy" not in front
    assert all(p["dialer-proxy"] == g.FRONT_GROUP for p in masque if p is not front)
    group = next(x for x in data["proxy-groups"] if x["name"] == g.FRONT_GROUP)
    assert group["proxies"] == fronts
    count, _ = v.check(data)
    assert count == 3


def test_front_hop_needs_distinct_entries(cfg):
    selected = [("162.159.198.1", 443), ("162.159.198.1", 500)]
    with pytest.raises(SystemExit):
        g.pick_fronts(selected, 2)


def test_front_hop_rejects_chain(cfg):
    template = g.read_text(os.path.join(ROOT, "configs", "base-template.yaml"))
    selected = [("162.159.198.1", 443), ("162.159.198.2", 443)]
    with pytest.raises(SystemExit):
        g.render_yaml(template, selected, cfg, ["www.cloudflareaccess.com"], 1280,
                      ["socks5://127.0.0.1:1080"], True,
                      fronts=["WARP | 162.159.198.1 | 443"])


def test_no_probe_still_drops_known_bad(tmp_path, monkeypatch):
    """跳过测速时也要剔除已知坏段，避免发布必然连不上的节点。"""
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "private_key": "PRIVATE",
        "endpoint_pub_key": "-----BEGIN PUBLIC KEY-----\nPUBLIC\n-----END PUBLIC KEY-----",
        "ipv4": "172.16.0.2", "ipv6": "2606:4700:110::1",
    }), encoding="utf-8")
    outdir = tmp_path / "dist"
    monkeypatch.setattr(sys, "argv", [
        "generate.py", str(cfg_path), str(outdir),
        "--no-probe", "--custom-endpoint", "162.159.194.1", "--count", "0",
        "--sub-token", "d" * 32,
    ])
    g.main()
    text = (outdir / "warp-masque.yaml").read_text(encoding="utf-8")
    assert "162.159.194.1" not in text.split("proxies:", 1)[1].split("proxy-groups:", 1)[0]
    health = g.read_json(str(outdir / "health.json"), {})
    assert health["published"] < health["total"]
    history = g.read_json(str(outdir / "health-history.json"), [])
    fails = history[0]["fails"]
    assert all(key.startswith("162.159.194.1:") for key in fails), fails


def test_history_penalty_demotes(ep):
    candidates = [("162.159.198.1", 443), ("162.159.198.2", 443)]
    failures = {"162.159.198.2:443": 3}
    picked = g.select_candidates(candidates, 1, ep, failures)
    assert picked == [("162.159.198.1", 443)]


def test_history_failures_sum(tmp_path):
    g.write_json(str(tmp_path / "health-history.json"), [
        {"fails": {"a:1": 1, "b:2": 1}}, {"fails": {"a:1": 1}},
    ])
    history = g.load_history(str(tmp_path))
    assert g.history_failures(history) == {"a:1": 2, "b:2": 1}


def test_validate_rejects_dialer_self_loop(cfg):
    template = g.read_text(os.path.join(ROOT, "configs", "base-template.yaml"))
    text = g.render_yaml(template, [("162.159.198.1", 443)], cfg,
                         ["www.cloudflareaccess.com"], 1280, [], True)
    data = yaml.safe_load(text)
    data["proxies"][0]["dialer-proxy"] = "入口 162.159.198.1 最快端口"
    with pytest.raises(SystemExit):
        v.check(data)


def test_register_normalize():
    import base64
    import register as r

    der = base64.b64encode(b"\x30\x81" + b"\x00" * 130).decode()
    pub = base64.b64encode(b"\x30\x59" + b"A" * 80).decode()
    config = r.normalize({"success": True, "content": {
        "private_key": der, "endpoint_pub_key": pub,
        "ipv4": "172.16.1.2", "ipv6": "2606:4700:110::2"}})
    assert config["register_source"] == "fallback"
    assert config["ipv4"] == "172.16.1.2"
    with pytest.raises(SystemExit):
        r.normalize({"success": False, "message": "rate limited"})
    with pytest.raises(SystemExit):
        r.normalize({"success": True, "content": {
            "private_key": base64.b64encode(b"\x7f" * 200).decode(),
            "endpoint_pub_key": pub, "ipv4": "172.16.1.2"}})


def test_trace_parse_colo():
    import verify_tunnel as vt
    trace = vt.parse_trace("fl=abc\nip=1.2.3.4\ncolo=HKG\nwarp=on\nkey=a=b\n")
    assert trace["colo"] == "HKG"
    assert trace["ip"] == "1.2.3.4"
    assert trace["warp"] == "on"
    assert trace["key"] == "a=b"
    assert vt.parse_trace("") == {}


def test_health_records_observed_colo(ep):
    nodes = [{"server": "162.159.198.1", "port": 443, "family": "v4", "ok": True,
              "latencyMs": 40, "method": "quic", "tier": "tunnel", "error": None,
              "unroutable": False, "verified": True, "kept": True, "colo": "HKG"},
             {"server": "162.159.199.1", "port": 443, "family": "v4", "ok": True,
              "latencyMs": 50, "method": "quic", "tier": "tunnel", "error": None,
              "unroutable": False, "verified": True, "kept": True, "colo": "HKG"},
             {"server": "162.159.199.2", "port": 443, "family": "v4", "ok": True,
              "latencyMs": 60, "method": "quic", "tier": "tunnel", "error": None,
              "unroutable": False, "verified": True, "kept": True, "colo": "NRT"}]
    health = g.make_health(nodes, nodes, 3, 1200, False, {"enabled": False}, ep)
    assert health["observedColo"]["source"] == "runner"
    assert health["observedColo"]["counts"] == {"HKG": 2, "NRT": 1}


def test_verification_carries_colo(ep):
    nodes = [{"server": "162.159.198.1", "port": 443, "tier": "quic", "kept": True,
              "verified": True, "latencyMs": 80}]
    verification = {"nodes": [{"server": "162.159.198.1", "port": 443, "ok": True,
                               "latencyMs": 70, "colo": "SJC", "exitIp": "104.28.1.1"}]}
    result, passed, _ = g.apply_verification(nodes, verification)
    assert passed == 1
    assert result[0]["colo"] == "SJC"
    assert result[0]["exitIp"] == "104.28.1.1"


def test_explicit_empty_list_overrides_fallback(tmp_path):
    """endpoints.json 里显式的 "v6": [] 表示不发布 IPv6，不能被兜底值填回来。"""
    path = tmp_path / "ep.json"
    path.write_text(json.dumps({"v4": ["162.159.198.1"], "v6": [], "ports": [443]}),
                    encoding="utf-8")
    ep = g.load_endpoints(str(path))
    assert ep["v6"] == []
    assert g.build_candidates(ep, include_v6=True) == [("162.159.198.1", 443)]


def test_explicit_empty_ports_is_an_error(tmp_path):
    path = tmp_path / "ep.json"
    path.write_text(json.dumps({"v4": ["162.159.198.1"], "ports": []}), encoding="utf-8")
    with pytest.raises(SystemExit):
        g.load_endpoints(str(path))


def test_health_uses_actual_sni_and_test_url(ep):
    nodes = [{"server": "162.159.198.1", "port": 443, "family": "v4", "ok": True,
              "latencyMs": 40, "method": "quic", "tier": "quic", "error": None,
              "unroutable": False, "verified": True, "kept": True}]
    health = g.make_health(nodes, nodes, 1, 1200, False, {"enabled": False}, ep,
                           snis=["a.example.com", "b.example.com"],
                           test_url="https://example.com/trace")
    assert health["sni"] == "a.example.com,b.example.com"
    assert health["testUrl"] == "https://example.com/trace"


def test_links_sni_matches_yaml(tmp_path, monkeypatch):
    """双轨模式下 H2 节点没有链接，H3 链接的 SNI 仍要和 YAML 里同一节点一致。"""
    import urllib.parse
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "private_key": "PRIVATE",
        "endpoint_pub_key": "-----BEGIN PUBLIC KEY-----\nPUBLIC\n-----END PUBLIC KEY-----",
        "ipv4": "172.16.0.2",
    }), encoding="utf-8")
    outdir = tmp_path / "dist"
    monkeypatch.setattr(sys, "argv", [
        "generate.py", str(cfg_path), str(outdir), "--no-probe", "--count", "12",
        "--transport", "both", "--h2-pool",
        "--sni-pool", "a.example.com,b.example.com,c.example.com",
        "--sub-token", "d" * 32,
    ])
    g.main()
    data = yaml.safe_load((outdir / "warp-masque.yaml").read_text(encoding="utf-8"))
    proxies = [p for p in data["proxies"] if p["type"] == "masque"]
    by_name = {p["name"]: p for p in proxies}
    order = {p["name"]: i for i, p in enumerate(proxies)}
    snis = ["a.example.com", "b.example.com", "c.example.com"]
    links = [line for line in
             (outdir / "warp-masque-links.txt").read_text(encoding="utf-8").splitlines() if line]
    assert len(links) == sum(1 for p in proxies if p.get("network") != "h2") > 0
    for link in links:
        parts = urllib.parse.urlsplit(link)
        name = urllib.parse.unquote(parts.fragment)
        query = urllib.parse.parse_qs(parts.query)
        # 链接里的 SNI 必须等于该节点在完整节点表中的 SNI，而不是 H3 子集里的重编号
        assert query["sni"][0] == snis[order[name] % len(snis)]
        assert by_name[name]["sni"] == query["sni"][0]


def test_verify_default_sni_pool_matches_generate():
    import verify_tunnel as vt
    assert vt.default_sni_pool({"sni_candidates": ["a.example.com", "b.example.com"]},
                               "a.example.com") == ["a.example.com", "b.example.com"]


def test_blank_test_url_falls_back_to_default(tmp_path):
    """workflow 把留空输入传成 ""，不能让空 url 流进 YAML。"""
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "private_key": "PRIVATE",
        "endpoint_pub_key": "-----BEGIN PUBLIC KEY-----\nPUBLIC\n-----END PUBLIC KEY-----",
        "ipv4": "172.16.0.2"}), encoding="utf-8")
    outdir = tmp_path / "dist"
    sys.argv = ["generate.py", str(cfg_path), str(outdir), "--no-probe", "--count", "2",
                "--test-url", "", "--sub-token", "b" * 32]
    g.main()
    data = yaml.safe_load((outdir / "warp-masque.yaml").read_text(encoding="utf-8"))
    urls = [item.get("url") for group in data["proxy-groups"] for item in [group] if group.get("url")]
    assert urls and all(url == g.TEST_URL for url in urls)
    health = json.loads((outdir / "health.json").read_text(encoding="utf-8"))
    assert health["testUrl"] == g.TEST_URL


def test_assign_snis_uses_published_order():
    """Runner 无 IPv6 时验证队列会变短，SNI 仍必须按发布列表的位置取。"""
    import verify_tunnel as vt
    snis = ["a.example.com", "b.example.com", "c.example.com"]
    nodes = [
        {"server": "2606:4700:103::1", "port": 443},
        {"server": "2606:4700:103::1", "port": 500},
        {"server": "162.159.198.1", "port": 443},
        {"server": "162.159.198.2", "port": 443},
    ]
    mapping = vt.assign_snis(nodes, snis)
    assert mapping[("162.159.198.1", 443)] == snis[2]
    assert mapping[("162.159.198.2", 443)] == snis[0]
