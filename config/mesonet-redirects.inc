# These are Apache redirects for mesonet Vhosts that should get punted
# to the cloudflare instance iem.weather.im
# The origin config does not include this file.

# These configs should have nginx handling on the origin and not
# "double-back" to the origin webfarm apache nodes, famous last words...
Redirect permanent /api/1 https://iem.weather.im/api/1
Redirect permanent /json/ https://iem.weather.im/json/
Redirect permanent /c/ https://iem.weather.im/c/
Redirect permanent /cache/ https://iem.weather.im/cache/
Redirect permanent /geojson/ https://iem.weather.im/geojson/
