# Making sense of IEM web configuration here

A horrid config is being carried until full Cloudflare usage is approved, so some
requests are going to Cloudflare and others answered directly for now.

## Virtual Hosts

| vhost | Route |
| iem.weather.im | Cloudflare instance -> anticyclone nginx -> local routing |
| {www.,}mesonet[1-4].agron.iastate.edu | Redirected to iem.weather.im |
| mesonet.agron.iastate.edu, iem.local | Front door for IEM Content, has redirects to Cloudflare |
| mesonet-origin.agron.iastate.edu | anticyclone nginx -> local routing |

## Configuration Files

| Filename | Purpose |
| 00iem-nginx.conf | The nginx config on anticyclone routing to origins or other local resources. |
| 00iem-origin.conf | The common Apache config shared by vhosts and origin. |
| 00iem-ssl.conf | The IEM https vhost wrapper. |
| 00iem.conf | The IEM http vhost wrapper. |
| mesonet-common.inc | Config shared between the origin and IEM Vhosts. |
| mesonet-origin.inc | The Apache config specific to the origin vhost. |
| mesonet-redirects.inc | The IEM vhost redirects going to Cloudflare -> origin |
