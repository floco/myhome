"""Constants for the My Home integration."""

from datetime import timedelta

DOMAIN = "myhome"

CONF_HOME_ID = "home_id"
CONF_DAYS_AHEAD = "days_ahead"

DEFAULT_DAYS_AHEAD = 7
MAX_DAYS_AHEAD = 60

SCAN_INTERVAL = timedelta(minutes=5)
REQUEST_TIMEOUT = 10

# A chore id that never exists: POSTing a completion for it returns 404 when
# the token may write and 403 when it is read-only, without changing anything.
PROBE_CHORE_ID = "__probe__"
