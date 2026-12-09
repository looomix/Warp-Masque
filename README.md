# Warp Masque

在 GitHub Actions 里注册 Cloudflare WARP 设备，生成 **Mihomo（Clash.Meta）MASQUE 订阅**与 **Shadowrocket `masque://` 链接**；附带静态页面，可在浏览器本地转换账号 JSON、查看订阅与自检。

> ⚠️ **使用前必读**：本项目是配置生成工具，不提供代理或 VPN 服务，与 Cloudflare 无关联。**不得用于规避所在地法律法规或上游服务条款**。完整条款见 [DISCLAIMER.md](DISCLAIMER.md)（中文，以此为准）与 [DISCLAIMER.en.md](DISCLAIMER.en.md)（English），含禁止用途、无担保、责任限制与法律风险提示；下载、克隆、fork 或使用生成物即视为已阅读并同意。

## 客户端支持

| 客户端 | 支持 | 说明 |
| --- | --- | --- |
| Mihomo / Clash.Meta | ✅ | 需 Alpha 内核 ≥ 1.19.0-alpha，稳定版报 `unknown proxy type: masque` |
| Shadowrocket | ✅ | 导入 `warp-masque-links.txt` 中的 `masque://` 链接 |
| sing-box / Surge / Quantumult X / Stash | ❌ | 不支持带 WARP 私钥的 MASQUE 出站 |

## 使用

1. Actions → `生成 WARP MASQUE 配置` → **Run workflow**。
2. 默认发布端点池全部 56 个节点（8 入口 × 7 端口）；`node_count` 填 N 只取前 N 个（会跨入口轮转，避免单个 IP 占满）。
3. `commit` **默认 `no`**，订阅只留在 artifact。仅当仓库为**私有**、且同时勾选 `commit=yes` 与 `publish_ack` 时，工作流才会把订阅写入 `configs/` 并更新 Pages；公开仓库会在提交前直接失败。
4. 打开 Pages 会自动读取 `configs/subscription.json`；也可以直接粘贴账号 JSON 在本地生成，不上传数据。

主要输入：

| 输入 | 说明 |
| --- | --- |
| `node_count` | 节点数量上限，`0` = 全部 56 个 |
| `probe` / `verify_tunnel` | 延迟探测 / mihomo Alpha 真实握手（要求 trace 返回 `warp=on`，能剔除假节点） |
| `transport` / `h2_pool` | 默认 h3；h2 可配合扩展地址池 |
| `sni_pool` / `mtu` / `cc` | SNI 轮换 / MTU / 拥塞控制 |
| `chain_proxy` | 二级代理，支持 `http(s)://`、`socks5://`，可带用户名密码 |
| `reuse_config` / `rotate_token` / `no_ipv6` / `keep_known_bad` / `legacy_path` | 复用账号（需私有仓库已发布 `configs/usque-config.json`） / 轮换订阅路径 / 不生成 IPv6 / 保留坏段 / 兼容旧固定路径 |

## 本地验证

```bash
python -m pip install pyyaml pytest
python -m pytest tests -q
python scripts/generate.py config.json dist --no-probe --count 0
python scripts/validate.py dist/warp-masque.yaml
# 可选：用 mihomo Alpha 实际加载校验
mihomo -t -f dist/warp-masque.yaml
```

`config.json` 是 usque 注册产物，包含私钥，不要提交。`configs/` 下含私钥的产物已被 `.gitignore` 默认排除，只有工作流在私有仓库校验通过后才用 `git add -f` 显式发布。

## 输出

`generate.py` 在输出目录生成 `warp-masque.yaml`、`warp-masque-links.txt`、`health.json`、`health-history.json`、`meta.json`、`subscription.json` 和 `sub-<token>.yaml`。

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

- `configs/` 下的订阅与账号文件含私钥，等同账号凭据。`.gitignore` 已默认排除这些产物，防止误提交；不要 `git add -f` 后公开推送，artifact 同理。
- 随机 token 路径**不是访问控制**：公开仓库任何人都能读到订阅地址。需要隔离请把仓库设为私有，或部署 `worker/`。
- 曾公开过私钥的账号建议在 WARP 后台删除设备并重新注册。
- 所有节点共用一个 WARP 账号，出口 IP 相同；多节点只是换入口，不是多地区落地。
- 避免高频运行工作流，Cloudflare 会风控设备注册；优先 `reuse_config`。
- 页面上的 **gh-proxy 镜像订阅地址会把含私钥的内容交给第三方服务器转发**，对方可能记录或篡改；仅在确有需要并已评估风险后使用，优先直连地址。
- 静态页面的账号库存在浏览器 `localStorage`（明文），共用设备或浏览器同步会扩大泄露面；用完请“一键清空”。
- **提交即公开**：`commit` 默认为 `no`；即使勾选，公开仓库也会在提交前被工作流拒绝。若在私有仓库发布，删除文件不能撤回 git 历史中的凭据，需重写历史并立即轮换密钥。

## 许可

独立实现，[AGPL-3.0-only](LICENSE)。[DISCLAIMER.md](DISCLAIMER.md)（中文，以此为准）与 [DISCLAIMER.en.md](DISCLAIMER.en.md)（English）中的免责与责任限制条款，依 AGPL-3.0 第 7 条作为附加条款一并适用。

## 合规与免责

> 本项目定位为**协议实现学习、客户端兼容性研究与经授权的合规网络调试**；它不是 VPN / 代理服务，不代注册账号、不转售流量、不提供落地 IP。作者与 Cloudflare, Inc. 及 usque、Mihomo、Shadowrocket 等项目的权利人**无隶属、合作、代理或授权关系**，相关商标归各自权利人所有。

使用前请完整阅读 [DISCLAIMER.md](DISCLAIMER.md)（中文为准）或 [DISCLAIMER.en.md](DISCLAIMER.en.md)（English）。以下是不可省略的要点，**完整条款以该文件为准**：

- **禁止用途**：规避依法实施的网络管理措施；转售、出租、代注册或搭建面向公众的“机场”/代理服务；批量注册或以自动化手段绕过 Cloudflare 风控；传播违法信息、实施网络攻击或为他人犯罪提供工具与帮助；受制裁或出口管制的主体与地区。
- **凭据风险**：生成物含 WARP 私钥，法律与事实上等同账号密码。公开仓库中的订阅地址任何人都能读到，**随机 token 不是访问控制**。泄露后请立即在 WARP 后台删除设备并重新注册。
- **无担保**：按“现状”提供，不保证节点可用、隧道真实生效、不被识别或封禁，也不保证配置符合特定客户端内核版本。
- **责任限制**：在适用法律允许的最大范围内，作者不承担任何间接、附带、特殊或后果性损失（含利润损失、数据丢失、账号封禁、业务中断、行政处罚、第三方索赔）；累计责任上限为零元。依法不得排除的责任（人身损害、故意或重大过失）不受本条限制。
- **用户补偿**：因您违法或违约使用、侵害第三方权利导致作者遭受索赔、处罚或费用的，您应全额补偿。
- **法律风险提示**：在中国大陆，未经批准自行建立或使用非法信道进行国际联网，可能被责令停止联网、警告、罚款并没收违法所得；提供专门工具或为他人网络犯罪提供帮助，可能触犯《刑法》第二百八十五条、第二百八十六条、第二百八十七条之二。**分发或商业化运营衍生版本的风险显著高于个人本地使用。**
- **适用法律**：中华人民共和国法律（不含港澳台），争议由作者主要居住地有管辖权的人民法院管辖。

上述内容不构成法律意见，也不能使依法应受禁止的行为合法化。您所在司法辖区的法律可能赋予您不可放弃的权利，本文件不排除该等权利。
