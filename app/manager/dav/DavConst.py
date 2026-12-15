"""Constants of the DAV tree of SOGo, shared by the DAV server and by what configures its clients. The names are the
ones of SOGo 5: the clients of an account set up on SOGo 5 keep their URLs."""

# Mount point of every DAV resource
DAV_ROOT_PATH: str = "/dav/"

# Name of the default calendar and of the default address book in the paths
DAV_DEFAULT_COLLECTION: str = "personal"

# Separator of the login "<login>!<alias>" of an account alias. macOS Contacts syncs a single address book per
# account and tells its accounts apart by login: the user adds one account per address book, the alias being
# the key of the address book. A login cannot contain it.
DAV_ACCOUNT_ALIAS_SEPARATOR: str = "!"
