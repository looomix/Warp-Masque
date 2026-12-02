# Warp Masque

在 GitHub Actions 里注册 Cloudflare WARP 设备，生成 **Mihomo（Clash.Meta）MASQUE 订阅**与 **Shadowrocket `masque://` 链接**；附带静态页面，可在浏览器本地转换账号 JSON、查看订阅与自检。

## 客户端支持

| 客户端 | 支持 | 说明 |
| --- | --- | --- |
| Mihomo / Clash.Meta | ✅ | 需 Alpha 内核 ≥ 1.19.0-alpha，稳定版报 `unknown proxy type: masque` |
| Shadowrocket | ✅（仅 H3） | 导入 `warp-masque-links.txt` 中的 `masque://` 链接；H2 节点没有对应链接 |
| sing-box / Surge / Quantumult X / Stash | ❌ | 不支持带 WARP 私钥的 MASQUE 出站 |

## 使用

1. Actions → `生成 WARP MASQUE 配置` → **Run workflow**。
2. 默认发布 H3 全部 56 个节点（8 入口 × 7 端口）；`node_count` 填 N 只取前 N 个（会跨入口轮转，避免单个 IP 占满）。
3. 勾选 `commit` 才会把订阅写入 `configs/` 并更新 Pages 上的地址，否则只留在 artifact。
4. 打开 Pages 会自动读取 `configs/subscription.json`；也可以直接粘贴账号 JSON 在本地生成，不上传数据。

主要输入：

| 输入 | 说明 |
| --- | --- |
| `node_count` | 节点数量上限，`0` = 当前传输模式全部（H3 56、H2 48、both 88；both + 扩展池 96） |
| `probe` / `verify_tunnel` | 延迟探测 / mihomo Alpha 真实握手（要求 trace 返回 `warp=on`，能剔除假节点） |
| `transport` / `h2_pool` | 默认 h3；可选 h2 或 both（一份订阅同时包含 H3/H2）；H2 扩展池用于更多候选地址 |
| `sni_pool` / `mtu` / `cc` | SNI 轮换 / MTU / 拥塞控制 |
| `chain_proxy` | 二级代理，支持 `http(s)://`、`socks5://`，可带用户名密码 |
| `direct_domains` / `direct_cidrs` | 自定义直连域名 / CIDR，规则排在代理规则前，并给域名配置国内 DNS |
| `reuse_config` / `rotate_token` / `no_ipv6` | 复用账号 / 轮换订阅路径 / 不生成 IPv6 |

### H2 与双轨

`configs/endpoints.json` 的 `h2_v4` 是 H2 候选样本，默认取 `162.159.198.3/90/171/254`；这些地址只服务 H2 模式，不会混进 H3 的 `v4`。H2 固定使用 `h2_ports`（443/8443/2053/2096/2087/2083）并走 TCP/TLS 探测；未开扩展池时仍使用这组端口和基础地址池。先用工作流的 `verify_tunnel` 抽样确认，再扩大范围。

`transport=both` 会在一份 YAML 里同时生成 H3 与 H2 节点：H3 继续使用 `WARP | ...` 命名，H2 使用 `WARP H2 | ...` 和 `network: h2`。`masque://` 无法表达 `network: h2`，所以 both 模式只导出 H3 链接，H2-only 模式不输出链接；H2 仅通过 Mihomo YAML 提供。

### 自定义直连

`direct_domains` 支持 `nas.local`、`*.intranet.example.com`；`direct_cidrs` 支持 `10.0.0.0/8`、`192.168.1.1`（自动补 `/32`）和 `fd00::/8`。规则会插在 AI/分流规则之前，命中后走 `🎯 全球直连`；域名同时写入 `nameserver-policy`，避免解析被代理 DNS 带偏。

只影响订阅生成，不会改变默认输出：两项留空时 YAML 与旧版一致。

## 本地验证

```bash
python -m pip install pyyaml pytest
python -m pytest tests -q
python scripts/generate.py config.json dist --no-probe --count 0
python scripts/validate.py dist/warp-masque.yaml
# 可选：用 mihomo Alpha 实际加载校验
mihomo -t -f dist/warp-masque.yaml
```

`config.json` 是 usque 注册产物，包含私钥，不要提交。

## 输出

`generate.py` 在输出目录生成 `warp-masque.yaml`、`warp-masque-links.txt`、`health.json`、`health-history.json`、`meta.json`、`subscription.json` 和 `sub-<token>.yaml`。`warp-masque-links.txt` 只包含 H3 节点；H2-only 时该文件为空，both 时只含 H3。

## 目录

```text
index.html                  静态页面（生成器 / 自检 / 二维码）
assets/                     页面脚本、样式、本地二维码库
configs/endpoints.json      端点池唯一数据源
configs/base-template.yaml  YAML 共享模板
scripts/generate.py         探测 + 生成订阅 / 链接 / 报告 / token
scripts/validate.py         结构与引用完整性校验
scripts/verify_tunnel.py    真实隧道握手验证
worker/                     可选订阅保护 Worker（KV + 签名 token + 密码）
docs/COMPARISON.md          同类项目对比与优化记录
```

## 安全

- `configs/` 下的订阅与账号文件含私钥，等同账号凭据，不要公开转发；artifact 同理。
- 随机 token 路径**不是访问控制**：公开仓库任何人都能读到订阅地址。需要隔离请把仓库设为私有，或部署 `worker/`。
- 曾公开过私钥的账号建议在 WARP 后台删除设备并重新注册。
- 所有节点共用一个 WARP 账号，出口 IP 相同；多节点只是换入口，不是多地区落地。
- 避免高频运行工作流，Cloudflare 会风控设备注册；优先 `reuse_config`。

## 许可

独立实现，AGPL-3.0。非官方项目，与 Cloudflare 无关联。使用 WARP 请遵守 Cloudflare 条款与当地法律。
