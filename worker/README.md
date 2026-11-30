# 订阅保护 Worker（可选）

给 GitHub Actions 生成的订阅加一层独立鉴权与缓存。Worker **不负责注册 WARP 设备**，只做：

- 订阅链接带 HMAC 签名 token，可在管理页一键轮换，旧链接立即 404；
- 订阅内容缓存到 KV，`profile-update-interval: 4` 让客户端每 4 小时更新；
- 4 小时过期才回源一次，多人同时拉取用 KV 锁避免并发回源；
- 管理页密码用 PBKDF2 + 随机盐保存，同 IP 连续失败 8 次锁 15 分钟；
- 回源地址与 Basic Auth 只存 KV，不出现在订阅链接里。

## 部署

```bash
cd worker
npx wrangler kv namespace create SUB_KV
# 把输出的 id 填进 wrangler.toml
npx wrangler deploy
```

首次打开 Worker 域名会要求设置管理密码。进入管理页后：

1. 在「回源配置」填入 Actions 发布到 Pages 的订阅地址，例如
   `https://<owner>.github.io/<repo>/configs/sub-<token>.yaml`；若该地址额外需要 Basic Auth，勾选选项并填写用户名/密码，这两项只存 KV，不会出现在订阅链接里；
2. 保存后页面上会显示形如 `https://<worker>/sub?token=<token>` 的订阅链接；
3. 把这条链接导入 Clash / Mihomo 即可。

## 与纯 Pages 方案的区别

| | 纯 GitHub Pages | 本 Worker |
| --- | --- | --- |
| 订阅路径 | 随机 token，但公开仓库里可读到 | 独立签名 token，可随时轮换 |
| 更新 | 订阅文件更新即生效 | 最多 4 小时缓存，过期回源 |
| 鉴权 | 无 | 管理页密码 + 订阅 token |
| 注册设备 | Actions | 仍由 Actions 完成 |

> 注意：token 路径本身不是访问控制——公开仓库的任何人都能读 `configs/subscription.json`。
> 真正需要隔离时请使用本 Worker，或把仓库设为私有。
