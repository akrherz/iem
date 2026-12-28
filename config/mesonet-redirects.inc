# These are Apache redirects for mesonet Vhosts that should get punted
# to the cloudflare instance iem.weather.im
# The origin config does not include this file.

# These configs should have nginx handling on the origin and not
# "double-back" to the origin webfarm apache nodes, famous last words...
Redirect permanent /archive/data https://iem.weather.im/archive/data
Redirect permanent /sites https://iem.weather.im/sites
