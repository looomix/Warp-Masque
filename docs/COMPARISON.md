# 同类项目对比与优化记录

对比时间：2026-12-02，2026-12-03 增补 `warp-mihomo` 一节的落地记录。星数取自 GitHub API，仅统计与该仓库直接相关的公开指标。

## 一、直接同类（WARP / MASQUE 生成与端点）

| # | 项目 | Stars | 语言 | 形态 | 可借鉴的点 |
| --- | --- | --- | --- | --- | --- |
| 1 | [Diniboy1123/usque](https://github.com/Diniboy1123/usque) | 1,570 | Go | CLI | 本项目依赖的 MASQUE 协议实现；注册、配置、SOCKS/HTTP 代理由它完成 |
| 2 | [bepass-org/warp-plus](https://github.com/bepass-org/warp-plus) | 1,974 | Go | CLI | Warp+Psiphon 组合、抗审查场景的可用性思路 |
| 3 | [ViRb3/wgcf](https://github.com/ViRb3/wgcf) | 8,949 | Go | CLI | 跨平台注册 WARP、配置文件生成的标准做法 |
| 4 | [yonggekkk/warp-yg](https://github.com/yonggekkk/warp-yg) | 4,662 | Shell | 一键脚本 | 面向新手的交互与多账号管理 |
| 5 | [DarknessShade/Masque-Generator](https://github.com/DarknessShade/Masque-Generator) | 59 | HTML | 纯前端 | 浏览器内即时生成、自带注册 API 池 |
| 6 | [BehradJi/warp-masque-actions](https://github.com/BehradJi/warp-masque-actions) | 0 | YAML | Actions | 工作流注册 + artifact 产物，不与仓库凭据混放 |
| 7 | [ircfspace/masque-plus](https://github.com/ircfspace/masque-plus) | 146 | Go | 启动器 | CIDR 扫描、`warp=on` 校验、失败跳过、密钥失效重注册 |
| 8 | [ircfspace/endpoint](https://github.com/ircfspace/endpoint) | 289 | HTML | 静态数据 | 端点池独立维护，供其他项目引用 |

## 二、生态参照（客户端 / 订阅 / 规则）

| # | 项目 | Stars | 语言 | 可借鉴的点 |
| --- | --- | --- | --- | --- |
| 9 | [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo) | 36,286 | Go | MASQUE 出站与策略组语义（本项目产物的运行内核） |
| 10 | [SagerNet/sing-box](https://github.com/SagerNet/sing-box) | 40,507 | Go | 统一出站抽象；也说明其官方内核不支持带私钥的 MASQUE |
| 11 | [sub-store-org/Sub-Store](https://github.com/sub-store-org/Sub-Store) | 11,024 | JavaScript | 订阅聚合、改写与多客户端输出 |
| 12 | [tindy2013/subconverter](https://github.com/tindy2013/subconverter) | 17,129 | C++ | 订阅格式转换的兼容性处理 |
| 13 | [ACL4SSR/ACL4SSR](https://github.com/ACL4SSR/ACL4SSR) | 7,021 | Python | 分流规则的组织方式与广告拦截 |
| 14 | [MetaCubeX/meta-rules-dat](https://github.com/MetaCubeX/meta-rules-dat) | 5,772 | Shell | MRS 规则集与 Geo 数据分发 |
| 15 | [Loyalsoldier/clash-rules](https://github.com/Loyalsoldier/clash-rules) | 29,580 | — | 规则集分层与更新频率 |
| 16 | [clash-verge-rev/clash-verge-rev](https://github.com/clash-verge-rev/clash-verge-rev) | 161,938 | TypeScript | 客户端内的延迟测试、订阅管理与状态展示 |
| 17 | [hiddify/hiddify-app](https://github.com/hiddify/hiddify-app) | 34,688 | Dart | 多平台客户端体验 |
| 18 | [2dust/v2rayN](https://github.com/2dust/v2rayN) | 121,917 | C# | 节点批量测速与分组 |
| 19 | [XTLS/Xray-core](https://github.com/XTLS/Xray-core) | 43,283 | Go | 出站协议扩展的边界 |
| 20 | [MetaCubeX/ClashMetaForAndroid](https://github.com/MetaCubeX/ClashMetaForAndroid) | 50,632 | Kotlin | 移动端订阅导入与内核能力提示 |

## 三、优化建议与落地情况

状态说明：✅ 已实施并验证；⏸ 评估后未做；❌ 明确不做。

| # | 建议 | 依据 | 状态 |
| --- | --- | --- | --- |
| 1 | 限量节点改为跨入口轮转：先按入口最优组合排序，再逐轮各取一个端口 | masque-plus / usque-custom-pro | ✅ 修复了原实现“轮转结果被全局排序覆盖”的死代码 |
| 2 | `--no-probe` 时在 health.json 写入 `skipped`，前端不再显示“0 已验证 / 端口全挂” | 自查 | ✅ 前后端契约一致 |
| 3 | 分流改用 MRS `ipcidr` 规则集，去掉 `GEOIP` 对 MMDB 的启动依赖 | meta-rules-dat / ACL4SSR | ✅ 启动更确定，少一次数据库下载 |
| 4 | `geox-url` 指向 jsDelivr，客户端不再直连 GitHub 下载 Geo 数据 | 自查 | ✅ 受限网络下也能启动 |
| 5 | 二级代理落成真实 `http`/`socks5` proxy，再挂进“链式出口”组 | mihomo 策略组语义 | ✅ 修复原实现把 URL 直接塞进策略组、mihomo 报 `not found` 的问题 |
| 6 | 发布前校验“死策略组 / 死 rule-provider / 悬空引用” | ACL4SSR / 自查 | ✅ 删除奈飞、应用净化两个未被规则引用的组 |
| 7 | 隧道验证没有可验证节点时输出空结果而不是中断工作流 | masque-plus | ✅ 首轮探测全失败时仍能发布 fallback |
| 8 | 诊断导出剔除订阅 token 与路径 | 自查 | ✅ 修正“脱敏报告仍含 token”的漏洞 |
| 9 | 删除硬编码 `3.1.0` 的“新版本”提示 | 自查 | ✅ 该比较无意义且会误报，整体移除 |
| 10 | 修正 GitHub Pages 用户站（`owner.github.io` 根仓库）的地址拼接 | 自查 | ✅ 避免生成 `/owner.github.io/owner.github.io` |
| 11 | 健康表与提示文本统一 HTML 转义 | 自查 | ✅ 防止被篡改的 health.json 注入页面 |
| 12 | 密钥失效 / 隧道 0 通过时自动重注册 | masque-plus | ⏸ 自动注册会放大 Cloudflare 风控，保留工作流告警与人工重跑 |
| 13 | 定期 CIDR 扫描并自动合并端点池 | masque-plus / endpoint | ⏸ 引入外部网络依赖与长时间扫描，收益低于失败成本 |
| 14 | 增加 sing-box / Xray 输出 | Sub-Store / subconverter | ❌ 官方内核不支持带 WARP 私钥的 MASQUE 出站，输出即误导 |
| 15 | 前置跳：`--front-hop N` 取 N 个 H3 入口当跳板，其余节点 `dialer-proxy` 指向跳板组 | warp-mihomo 的 front/exit 双跳 | ✅ 生成期可表达，与 `chain_proxy` 互斥，默认关闭 |
| 16 | 429 时改用浏览器风格端点降级注册，并校验 SEC1 私钥与 IP | warp-mihomo 的 fallback 注册 | ✅ `scripts/register.py`，工作流开关 `fallback_register` |
| 17 | 用历史探测记录给反复失败的入口降权 | warp-mihomo 的轮换/健康策略 | ✅ `health-history.json` 记录真实失败，最近 5 次累计 ≥2 次降权 |

## 四、结论

`warp-mihomo` 与本文其余项目形态不同：它是常驻网关（容器内 TUN + 运行期轮换、双跳、drain 不中断），我们是订阅生成器。两者底层都是 WARP MASQUE 注册 + 任播端点，但它的 staged/canary/overlap 依赖进程常驻，静态订阅无法复刻，因此只吸收了三条与生成期相关的做法（见上表 15–17）。

直接同类的共同短板是“能生成、但难以证明可用”。本项目的差异点是把 **QUIC 探测、`warp=on` 真实握手、发布前完整性校验**串成一条链；本轮优化集中在“少依赖、可验证、无死代码”，没有扩展新的客户端格式。
