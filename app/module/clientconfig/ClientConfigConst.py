# Seconds a download of a configuration profile lasts: its link is opened once, right after it is asked
CLIENT_CONFIG_DOWNLOAD_SECONDS: int = 300
# Cache key of a download, the digest of its token appended: the token itself never reaches the logs of the cache
CLIENT_CONFIG_DOWNLOAD_KEY_PREFIX: str = "clientconfig:download:"
# Random bytes of a download token
CLIENT_CONFIG_DOWNLOAD_TOKEN_BYTES: int = 32
