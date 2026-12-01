# 同类开源项目对比与优化记录

对比时间：2026-12-01。对象为 GitHub 上与「WARP / MASQUE 配置或订阅生成」直接相关的项目。

## 一、对比对象

| # | 项目 | 形态 | 核心定位 |
| --- | --- | --- | --- |
| 1 | [Diniboy1123/usque](https://github.com/Diniboy1123/usque) | Go CLI | Cloudflare WARP MASQUE 协议的独立实现，注册 / 生成配置 / 本地 SOCKS 代理。是多数衍生项目的上游 |
| 2 | [DarknessShade/Masque-Generator](https://github.com/DarknessShade/Masque-Generator) | 纯前端单页 | 浏览器里即时生成 Xray / Clash / Shadowrocket / MahsaNG 配置，自带 4 个注册 API 池 |
| 3 | [BehradJi/warp-masque-actions](https://github.com/BehradJi/warp-masque-actions) | GitHub Actions | 用工作流注册 WARP 并发布 MASQUE 订阅，多节点 + 分流规则 |
| 4 | [dogdogpeng/usque-custom-pro](https://github.com/dogdogpeng/usque-custom-pro) | 脚本 + Actions | usque 的增强封装：节点策略、多客户端输出、测速优选 |
| 5 | [ircfspace/masque-plus](https://github.com/ircfspace/masque-plus) | Go 启动器 | 托管 usque：CIDR 端点扫描 + `warp=on` 校验 + 连续失败跳过 + 密钥失效自动重注册 |
| 6 | [ircfspace/endpoint](https://github.com/ircfspace/endpoint) | 静态数据 | 维护 Warp / Masque 推荐端点（`ip.json` / `v2.json`），供其他项目引用 |

## 二、能力矩阵

| 能力 | usque | Masque-Generator | warp-masque-actions | usque-custom-pro | masque-plus | endpoint | **本项目** |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 免安装使用 | ❌ | ✅ 网页 | ✅ 网页 + Actions | ✅ | ❌ 需二进制 | ✅ 数据 | ✅ 网页 + Actions |
| 自动注册 | ✅ CLI | ✅ API 池 | ✅ | ✅ | ✅ | — | ✅ |
| 账户复用 | 手动 JSON | 粘贴 / 导入 | 有限 | ✅ | ✅ `config.json` | — | ✅ `reuse_config` + 浏览器账户库 |
| 端点池 | 手动指定 | 内置固定列表 | 硬编码 | 硬编码 | CIDR 扫描 | 维护列表 | ✅ `endpoints.json` 单一数据源 |
| 真实隧道验证 | 本身即隧道 | 仅 trace 提示 | 无 | 测速 | ✅ `warp=on` | — | ✅ mihomo 逐节点 + `warp=on` |
| 订阅链接 | ❌ | ❌ | ✅ | ✅ | ❌ SOCKS | — | ✅ token 订阅 + 轮换 |
| 分流规则 | ❌ | ✅ Iran/China | ✅ ACL4SSR | ✅ | ❌ | — | ✅ MRS + ACL4SSR + AI/流媒体 |
| 二维码 | ❌ | ❌ | 部分 | 部分 | ❌ | — | ✅ 本地生成、不外传 |
| 链式代理 | ❌ | Clash 可选 provider | ✅ | ✅ | TODO | — | ✅ `dialer-proxy` |
| H2 / H3 切换 | ✅ | ✅ | ✅ | ✅ | ✅ | — | ✅ |
| 页面内本地生成 | ❌ | ✅ | ❌ | ❌ | ❌ | — | ✅ |
| 发布前完整性校验 | — | — | 弱 | 弱 | — | — | ✅ token/路径/节点数/link 一致性 |
| sing-box 输出 | ❌ | ❌ | ❌ | 宣称 | ❌ | — | ✅ **已移除**（官方不支持，避免误导） |

## 三、本次优化（12 项）

> 状态：✅ 已实施并验证；⏸ 评估后未做，附原因。

| # | 优化 | 来源 | 状态 |
| --- | --- | --- | --- |
| 1 | 二维码弹窗：`[hidden]` 被 `display:grid` 覆盖导致常驻、关不掉；改为全局 `[hidden]` 兜底，并补 Esc / 点遮罩关闭、生成失败提示 | 用户反馈 | ✅ |
| 2 | 删除 sing-box JSON 输出：官方内核无此 outbound，导入必报 unknown，属误导功能 | 自查 | ✅ |
| 3 | 删除 `template.js` 内嵌模板副本，前端直接读 `configs/base-template.yaml`，消除两份模板漂移 | 自查 | ✅ |
| 4 | 删除 `scripts/egress_check.py`：无任何入口的僵尸脚本，功能与 `health.json` 重叠 | 自查 | ✅ |
| 5 | 隧道验证升级为校验 `warp=on` / `warp=plus`，避免「能回包但没走 WARP」的假阳性 | masque-plus | ✅ |
| 6 | 工作流加输出完整性校验：token 32 位十六进制、`subscription.json` 路径与实际文件一致、`meta.json` 一致、发布节点数 > 0、`links.txt` 行数与 YAML `proxies` 中 masque 节点数一致 | 自查 | ✅ |
| 7 | Clash 导入链接改为直连 Pages，不再把含私钥的订阅地址交给第三方 `gh-proxy` 转发 | 自查 | ✅ |
| 8 | CI 增加 `py_compile` 与 `node --check` 语法检查 | 自查 | ✅ |
| 9 | 端点池读取：文件缺失时告警兜底、关键字段为空直接报错，不再静默使用代码里的第二份副本 | 自查 | ✅ |
| 10 | 隧道验证 0 通过时明确告警，提示可能是密钥失效，建议 `reuse_config=false` 重注册 | masque-plus | ✅ |
| 11 | README 增加客户端支持矩阵，明确 sing-box / Surge / QX / Stash 不支持，避免误导入 | Masque-Generator | ✅ |
| 12 | 端点池从上游 `endpoint` 项目自动合并候选 | ircfspace/endpoint | ⏸ 未做：引入外部网络依赖会新增失败点，收益低于风险；当前 `endpoints.json` 已够用，`sources` 字段保留供手动更新 |

## 四、有意保留但不扩大的部分

- **Xray 输出**（Masque-Generator 支持）：Xray 对 WARP 密钥 MASQUE 的支持并不稳定，贸然输出会重演 sing-box 的「假功能」问题，因此不做。
- **MahsaNG 噪声/分片参数**：面向特定地区网络，通用价值有限，保留在 `masque://` 链接的可扩展空间，不单独建 UI。
- **多地区落地**：所有节点仍是同一个 WARP 账号的不同接入点，出口 IP 相同。这点在 README 已如实说明，不做虚假承诺。
