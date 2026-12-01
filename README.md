# Cloudflare WARP 配置生成器（Warp-Masque free）

用 GitHub Actions 在服务端注册/复用 WARP 设备，分级探测并真实验证 MASQUE 端点，生成 **Mihomo / Clash.Meta** 订阅与 **Shadowrocket `masque://`** 链接。静态页面即可使用；需要更强隔离时可部署可选 Worker 保护订阅。

> 客户端支持矩阵
>
> | 客户端 | 是否支持 | 说明 |
> | --- | --- | --- |
> | Mihomo / Clash.Meta | ✅ | 必须 **Alpha 内核 ≥ 1.19.0-alpha**；稳定版报 `unknown proxy type: masque` |
> | Shadowrocket | ✅ | 用 `masque://` 链接导入（输出里的 `warp-masque-links.txt`） |
> | sing-box | ❌ | 官方内核没有带 WARP 私钥的 MASQUE outbound，本项目**不提供** sing-box 配置 |
> | Surge / Quantumult X / Stash | ❌ | 不支持 MASQUE 或 `dialer-proxy` |

## 功能

| 能力 | 说明 |
| --- | --- |
| 云端生成 | Runner 内运行 `usque` 注册设备；也可勾选 `reuse_config` 复用仓库里现有账号，避免频繁注册触发风控 |
| 端点单一数据源 | `configs/endpoints.json` 同时供 `scripts/generate.py` 与前端使用；失效端点只改这一处，不再有硬编码第二份 |
| 分级探测 | QUIC 版本协商判断 UDP 可达；TLS 探测判断 H2；`endpoints.json` 中“回包但握手失败”的网段默认剔除 |
| 真实隧道验证 | 勾选 `verify_tunnel` 后，Runner 下载 mihomo Alpha，逐节点发真实请求。测试地址为 `cdn-cgi/trace` 时要求返回 **`warp=on`**（证明真的走了 WARP 隧道），否则视为假阳性；通过才升级为 `tunnel` 级 |
| 分层竞速 | 每个入口 IP 先选最快端口，`自动选择` 只在入口组之间竞速；`lazy: true` + 300s / 50ms / 3000ms 参数 |
| 多客户端输出 | Mihomo YAML 订阅 + `masque://` 链接（参数对齐 Shadowrocket：逗号不转义、`cc` 留空、带 `flag`） |
| 分流规则 | MRS 规则集 + ACL4SSR 补充源 + GEOIP LAN/CN + AI / 流媒体策略组；AI 服务域名内联优先匹配 |
| 订阅保护 | 订阅路径带 128 bit 随机 token；`rotate_token` 轮换后旧路径立即删除；可选 Worker 提供独立签名 token 与密码保护 |
| 配置校验 | `validate.py` 做结构与引用完整性检查；流水线再做**输出完整性校验**（token 格式、路径一致、节点数非零、links 与 YAML 节点数一致）+ `mihomo -t` 真实加载；`pytest` 与 JS 语法检查随工作流运行 |
| 常用选项 | 节点数量预设 / 自定义 1–500、H2 扩展地址池、SNI 候选池轮换、MTU 预设、HTTP/SOCKS5 二级代理、自定义附加 Endpoint |
| 诊断 | `health.json` 分级统计 + `health-history.json` 最近 30 次趋势；浏览器自检；页面可导出脱敏诊断 |
| 前端体验 | 本机账户库、演示模式、三步向导、版本提示、二维码订阅、脱敏诊断导出、60 秒自动清空与倒计时 |

## 使用

1. Actions 中打开 `generate-warp.yml`，点 **Run workflow**。
2. 常用输入：
   - `node_count`：节点数，推荐 13 / 32 / 48；0 表示全部 56 个。
   - `probe` / `verify_tunnel`：基础探测 / 真实隧道握手验证（后者更慢但更准）。
   - `transport` / `h2_pool`：H3 默认；H2 配合扩展池可批量生成候选。
   - `sni_pool` / `chain_proxy` / `custom_endpoint`：SNI 轮换 / 二级代理落地 / 附加 Endpoint。
   - `mtu` / `cc` / `test_url`：MTU、拥塞控制、url-test 探测地址。
   - `no_ipv6` / `keep_known_bad`：不生成 IPv6 / 保留已标记坏段（一般不建议）。
   - `rotate_token`：轮换订阅 token，旧 YAML 会一起删除。`legacy_path`：兼容旧固定路径（不建议长期开启）。
   - `reuse_config`：复用现有 `configs/usque-config.json`。
   - `commit`：默认关闭；勾选后才把含私钥的文件提交到仓库并发布订阅。
3. 流程：安装依赖并跑测试 → 注册或复用账号 → 下载 mihomo Alpha → 生成订阅（第一轮）→ 可选隧道验证 → 合并验证结果重新生成 → `validate.py` + `mihomo -t` 校验 → 复制到 `configs/` → 按需 commit → 上传 artifact。
4. 页面打开时自动读取 `configs/subscription.json` 得到订阅地址；也可以本地粘贴账号 JSON 直接转换。

> 需要 **Mihomo Alpha** 内核（>= 1.19.0-alpha），稳定版不支持 `type: masque`。
> 订阅里的节点是同一个 WARP 账号的不同接入地址，出口 IP 相同；多节点解决的是某 IP/端口被墙或限速时能自动换一个，不是多地区落地。

## 目录

```text
index.html                            静态页面（生成器 / 自检 / 向导 / 二维码）
assets/app.js                         本地转换、端点池读取、账户库、诊断
assets/qrcode.min.js                  本地二维码库（不向第三方发送订阅地址）
assets/style.css                      样式
docs/COMPARISON.md                    与 6 个同类项目的对比及优化记录
configs/base-template.yaml            YAML 共享模板（Python 与前端共用）
configs/endpoints.json                端点池唯一数据源
scripts/generate.py                   探测 + 多格式输出 + meta + token
scripts/validate.py                   结构与引用完整性校验
scripts/verify_tunnel.py              mihomo Alpha 真实隧道握手验证
tests/test_generate.py                16 项生成逻辑回归测试
worker/                               可选订阅保护 Worker（KV + 签名 token + 密码）
.github/workflows/generate-warp.yml   生成工作流
configs/                              已发布订阅、账号、健康报告与 token
```

## 本地开发

```bash
python -m pip install pyyaml pytest
python -m pytest tests -q
python scripts/generate.py configs/smoke-config.json dist --no-probe --count 12
python scripts/validate.py dist/warp-masque.yaml
node --check assets/app.js
```

隧道验证需要 mihomo Alpha 二进制，见 `scripts/verify_tunnel.py --help`。

## 隐私与安全

- `configs/` 下的订阅、账号文件与 artifact 均含私钥，等同账号凭据。
- **随机 token 路径不是访问控制**：公开仓库里任何人都能读 `configs/subscription.json`。需要隔离请把仓库设为私有，或部署 `worker/` 用独立签名 token + 密码保护。
- `rotate_token` 会删除旧订阅文件；Worker 管理页轮换 token 后旧链接立即 404。
- 一键清空会写入 localStorage，刷新后保持空白；按钮变“恢复生成信息”可重新载入。
- 前端的账户库、清空标记、向导状态只存在本机浏览器，不上传。
- 避免高频运行工作流，Cloudflare 会风控设备注册；优先用 `reuse_config`。

## 迁移说明（旧订阅地址）

默认不再发布固定路径 `configs/warp-masque.yaml`。老订阅用户需要重新导入页面显示的新地址；如需过渡，可在 Run workflow 时勾选 `legacy_path`，但不建议长期开启。

## 许可

独立实现，AGPL-3.0。非官方项目，与 Cloudflare、Amnezia 无关联。使用 WARP 请遵守 Cloudflare 条款与当地法律。
