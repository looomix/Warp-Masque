# Warp Masque

GitHub Actions 版 Cloudflare WARP 配置生成器：Runner 内注册或复用 WARP 设备，探测 MASQUE 端点，输出 **Mihomo（Clash.Meta）** 订阅与 **Shadowrocket** `masque://` 链接；附静态页面，可在浏览器本地转换账号 JSON、查看订阅与二维码。

## 客户端支持

| 客户端 | 支持 | 说明 |
| --- | --- | --- |
| Mihomo / Clash.Meta | ✅ | 需 Alpha 内核 ≥ 1.19.0-alpha，稳定版报 `unknown proxy type: masque` |
| Shadowrocket | ✅ | 导入 `configs/warp-masque-links.txt` 里的 `masque://` 链接 |
| sing-box / Surge / Quantumult X / Stash | ❌ | 不支持带私钥的 MASQUE 出站 |

## 使用

1. Actions → `生成 WARP MASQUE 配置` → **Run workflow**。
2. 默认生成端点池全部 **56 个节点**（8 个入口 × 7 个端口）；填 `node_count` 可只取前 N 个。
3. 勾选 `commit` 才会把订阅提交到 `configs/` 并更新页面上的订阅地址，否则只留在 artifact。
4. 打开页面自动读取 `configs/subscription.json` 得到订阅地址；也可直接粘贴账号 JSON 在本地转换。

常用输入：

| 输入 | 说明 |
| --- | --- |
| `node_count` | 节点数量上限，`0` = 全部 56 个 |
| `probe` / `verify_tunnel` | 延迟探测 / mihomo Alpha 真实握手（要求 `warp=on`，更慢但能剔除假节点） |
| `transport` / `h2_pool` | 默认 h3；h2 需配合扩展地址池 |
| `sni_pool` / `mtu` / `cc` | SNI 轮换 / MTU / 拥塞控制算法 |
| `no_ipv6` / `keep_known_bad` / `rotate_token` / `legacy_path` / `reuse_config` | 不生成 IPv6 / 保留坏段 / 轮换订阅路径 / 兼容旧固定路径 / 复用现有账号 |

## 目录

```text
index.html                     静态页面（生成器 / 自检 / 二维码）
assets/                        页面脚本、样式、本地二维码库
configs/endpoints.json         端点池唯一数据源（探测与前端共用）
configs/base-template.yaml     YAML 共享模板
scripts/generate.py            探测 + 生成订阅 / 链接 / 报告 / token
scripts/validate.py            订阅结构与引用校验
scripts/verify_tunnel.py       mihomo Alpha 真实隧道握手验证
tests/test_generate.py         生成逻辑回归测试
worker/                        可选订阅保护 Worker（KV + 签名 token + 密码）
.github/workflows/             生成工作流
docs/COMPARISON.md             同类项目对比
```

## 本地验证

```bash
python -m pip install pyyaml pytest
python -m pytest tests -q
python scripts/generate.py configs/usque-config.json dist --no-probe --count 0
python scripts/validate.py dist/warp-masque.yaml
```

## 注意

- `configs/` 下的订阅与账号文件含私钥，等同账号凭据，不要公开转发；artifact 同理。
- 随机 token 路径**不是访问控制**：公开仓库任何人都能读到订阅地址。需要隔离请把仓库设为私有，或部署 `worker/` 做签名 token + 密码保护。
- 端点失效只改 `configs/endpoints.json`，代码与前端都会跟随。
- 所有节点共用一个 WARP 账号，出口 IP 相同；多节点解决的是某个入口 IP/端口被限速或阻断时能换一个，不是多地区落地。
- 避免高频运行工作流，Cloudflare 会风控设备注册；优先勾选 `reuse_config`。

## 许可

独立实现，AGPL-3.0。非官方项目，与 Cloudflare 无关联。使用 WARP 请遵守 Cloudflare 条款与当地法律。
