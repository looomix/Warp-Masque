/* 共享模板：优先读取 configs/base-template.yaml，失败时用下面的内嵌副本。
   与 scripts/generate.py 使用同一个文件，避免本地生成与云端生成行为不一致。 */
window.MASQUE_TEMPLATE = `# Warp-Masque free · MASQUE 订阅（configs/base-template.yaml 渲染）
# 生成时间: __TIME__
# 提示：proxy 的 private-key 等同账号凭据，请勿公开转发本文件。
# 需要 Mihomo Alpha >= 1.19.0-alpha；稳定版会报 unknown proxy type: masque。

mode: rule
allow-lan: false
mixed-port: 7890
bind-address: __BIND__
ipv6: __IPV6__
unified-delay: true
tcp-concurrent: true
log-level: info
global-ua: clash.meta
profile-update-interval: 4

external-controller: 127.0.0.1:9090
profile:
  store-selected: true
  store-fake-ip: true

sniffer:
  enable: true
  sniff:
    HTTP:
      ports: [80, 8080-8880]
      override-destination: true
    TLS:
      ports: [443, 8443]
    QUIC:
      ports: [443, 8443]

dns:
  enable: true
  ipv6: __IPV6__
  listen: 0.0.0.0:1053
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:
    - geosite:private
    - geosite:cn
    - "*.lan"
    - "*.local"
    - "*.msftconnecttest.com"
    - "*.msftncsi.com"
    - time.windows.com
    - time.apple.com
  use-hosts: true
  respect-rules: true
  default-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  nameserver:
    - https://223.5.5.5/dns-query
    - https://1.12.12.12/dns-query
  nameserver-policy:
    "geosite:cn,private":
      - https://223.5.5.5/dns-query
      - https://1.12.12.12/dns-query
    "geosite:geolocation-!cn":
      - https://1.1.1.1/dns-query
      - https://8.8.8.8/dns-query
  proxy-server-nameserver:
    - 223.5.5.5
    - 119.29.29.29

proxies:
__PROXIES__

proxy-groups:
__PROXY_GROUPS__
__RULES_BLOCK__
`;

window.loadMasqueTemplate = async function (fetchText) {
  const remote = await fetchText("configs/base-template.yaml");
  if (remote && remote.includes("__PROXIES__")) {
    window.MASQUE_TEMPLATE = remote;
    return "configs/base-template.yaml";
  }
  return "内嵌模板";
};
