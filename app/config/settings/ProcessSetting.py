from typing import Any, Annotated, Literal

from pydantic import Field, ValidationError, BeforeValidator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.utils.exceptions import BugException, AggravatedException

# Path to the process configuration file (key=value format).
# Environment variables always take precedence over values defined in this file.
PROCESS_CONF_PATH = "/etc/sogo/process.conf"
DEFAULT_SECRET_KEY = "90777fd15f122afad7f16f65895feaec5394b053847cb8beab51a7969b2ac75c"

def _lowercase(v: str) -> str:
    return v.lower() if isinstance(v, str) else v

class FlaskConfig(BaseSettings):
    """
    Contains settings for Flask application
    """

    model_config = SettingsConfigDict(
        env_file=PROCESS_CONF_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    #Flask
    ######

    #Set you own secret key for production
    SECRET_KEY: str = Field(DEFAULT_SECRET_KEY, min_length=32)

    #Flas CORS
    CORS_ORIGINS: str = "*" #comma-separated list of allowed origins


    #Flask smorest
    ##############

    #Serve the swagger
    DO_SWAGGER: bool = True

    #Flask smorest config for ui api
    BASIC_API_TITLE: str               = "SOGo API"
    BASIC_API_VERSION: str             = "v1"
    BASIC_OPENAPI_VERSION: str         = "3.0.2"
    BASIC_OPENAPI_URL_PREFIX: str      = "/"
    BASIC_OPENAPI_JSON_PATH: str       = "openapi-basic.json"
    BASIC_OPENAPI_SWAGGER_UI_PATH: str = "/swagger-basic"
    BASIC_OPENAPI_SWAGGER_UI_URL: str  = "https://cdn.jsdelivr.net/npm/swagger-ui-dist/"
    BASIC_API_SPEC_OPTIONS: dict = {'security': [{"bearerAuth": []}], 'components': {
            "securitySchemes":
                {
                    "bearerAuth": {
                        "type": "http",
                        "scheme": "bearer",
                        "bearerFormat": "JWT"
                    }
                }
        }}


    #Flask smorest config for admin api
    ADMIN_API_TITLE: str               = "Sogo Admin API"
    ADMIN_API_VERSION: str             = "v1"
    ADMIN_OPENAPI_VERSION: str         = "3.0.2"
    ADMIN_OPENAPI_URL_PREFIX: str      = "/"
    ADMIN_OPENAPI_JSON_PATH: str       = "openapi-admin.json"
    ADMIN_OPENAPI_SWAGGER_UI_PATH: str = "/swagger-admin"
    ADMIN_OPENAPI_SWAGGER_UI_URL: str  = "https://cdn.jsdelivr.net/npm/swagger-ui-dist/"
    ADMIN_API_SPEC_OPTIONS: dict = {'security': [{"bearerAuth": []}], 'components': {
            "securitySchemes":
                {
                    "bearerAuth": {
                        "type": "http",
                        "scheme": "bearer",
                        "bearerFormat": "JWT"
                    }
                }
        }}



class ProcessSetting(FlaskConfig):
    """
    Contains all SOGo relative settings
    """
    SOGO_P_REDIS_URL: str #Url of the redis server
    SOGO_P_REDIS_RESP_3: bool = True # Version of RESP, 3 is strongly recommanded

    SOGO_P_VOUCHER_SECRET: str = Field(..., pattern=r"^[A-Za-z0-9_-]{32}$") #Fernet key must be an url-safe 32 char string in utf-8.
    SOGO_AES_ENC_KEY: str #32 bytes key for AES-256

    SOGO_P_DB_TYPE: Annotated[Literal["postgresql", "mysql"], BeforeValidator(_lowercase)] = Field("postgresql")
    SOGO_P_DB_NAME: str = "sogo"
    SOGO_P_DB_USER: str = "admin"
    SOGO_P_DB_PASS: str = "admin"
    SOGO_P_DB_HOST: str = "localhost"
    SOGO_P_DB_PORT: int = Field(5432, ge=1, le=65535)
    SOGO_P_DB_SSL: bool = False #Require TLS. False: TLS used only if the server offers it, never verified
    # Certificate check when SOGO_P_DB_SSL is true: trusted -> check cert and hostname, legacy/none -> no check
    SOGO_P_DB_CHECK_CERT: Annotated[Literal["trusted", "legacy", "none"], BeforeValidator(_lowercase)] = Field("trusted")
    SOGO_P_DB_CA_PATH: str = "" #CA cert used with trusted (postgresql: replaces the system CAs, mysql: added to them)
    SOGO_P_DB_ENC: str  = "utf8" #encoding, needed or autodetected ?

    # Backend selecting the ClientStorage implementation (ClientStorage<Type>): database, filesystem, webdav...
    # Changing it does not move the files already stored.
    SOGO_P_STORAGE_TYPE: Literal["database", "filesystem"] = "database"
    # Folder of the filesystem storage, absolute and existing. /tmp is for development only: it is neither kept nor
    # shared. On several hosts or pods, a volume shared in read and write (NFS...) mounted at this path by every
    # instance (API, DAV, agent), all run by the same user: the files are readable by their owner only.
    SOGO_P_STORAGE_PATH: str = "/tmp"

    SOGO_LOG_PATH: str = "/var/log/sogo/sogo.log"

    SOGO_INIT_SYSTEM_SETTINGS_PATH: str = ""
    SOGO_INIT_DOMAIN_SETTINGS_PATH: str = ""
    SOGO_INIT_USER_SETTINGS_PATH: str = ""
    # Public-facing base URL (scheme + host[:port]) used to build absolute capability URLs
    # served to external clients. Required behind a reverse proxy, where the host seen by Flask
    # differs from the public one. Empty: fall back to Flask's own external URL.
    SOGO_P_PUBLIC_BASE_URL: str = ""
    # Number of trusted reverse proxies in front of SOGo (X-Forwarded-For hops to trust).
    # 0: X-Forwarded-For is ignored and the client IP is the TCP peer. Must match the deployment:
    # too low, every client has the IP of the proxy (per IP limits shared by everyone);
    # too high, clients can spoof their IP.
    SOGO_P_PROXY_FIX_X_FOR: int = Field(0, ge=0, le=5)

    # --- MFA ---
    # Key encrypting the MFA secrets (TOTP) stored in the database, at least 32 chars.
    # Independent from SOGO_P_VOUCHER_SECRET, so the voucher secret can be rotated without
    # losing the enrollments. Empty: derived from SOGO_P_VOUCHER_SECRET (development only).
    SOGO_P_MFA_KEY: str = Field("", pattern=r"^$|^.{32,}$")
    # Previous MFA keys, comma separated, only used to decrypt (key rotation without re-enrollment).
    SOGO_P_MFA_KEY_PREVIOUS: str = ""
    # Wrong MFA codes per client IP (IPv6: per /64) during SOGO_P_MFA_RL_IP_WINDOW, all domains together.
    # Keep it high: a company behind one NAT shares one IP. The per user limit is the main protection.
    SOGO_P_MFA_RL_IP_MAX: int = Field(200, ge=10)
    SOGO_P_MFA_RL_IP_WINDOW: int = Field(300, ge=60, le=3600)

    # --- Debug ---
    # Longest time, in hours, debug levels below WARNING or a user trace can last (debug settings).
    # Debug logs can hold private data: they always end.
    SOGO_P_DEBUG_MAX_HOURS: int = Field(168, ge=1)

    # Agent (Celery) — broker and result backend reuse SOGO_P_REDIS_URL. Only the
    # process-wide settings are exposed here. Per-job settings (soft / hard timeout,
    # retry policy) belong to each JobRequest and are set at job definition time.
    # Defaults are tuned for the dev container; production overrides via env vars.

    # Number of worker processes spawned by `poetry run agent`. ~1 per CPU is a sensible
    # ceiling for IO-bound jobs; raise it for CPU-bound parsing.
    SOGO_P_AGENT_WORKER_CONCURRENCY: int = 4
    # Redis visibility timeout: a reserved message is redelivered if the worker hasn't acked
    # within this delay. Must exceed the longest job we run, otherwise we get phantom
    # double executions when Redis re-queues an in-flight job.
    SOGO_P_AGENT_BROKER_VISIBILITY_TIMEOUT_SECONDS: int = 6 * 3600
    # Messages prefetched per worker. 1 keeps long jobs isolated; raise it only for very
    # short jobs where the broker round-trip dominates.
    SOGO_P_AGENT_WORKER_PREFETCH_MULTIPLIER: int = 1
    # How long a JobState stays in cache after the job is completed (post-mortem window).
    SOGO_P_AGENT_JOB_STATE_TTL_SECONDS: int = 3 * 24 * 3600
    # Age beyond which an agent job blob is purged from the file storage by the cleanup job.
    SOGO_P_AGENT_LARGE_STORE_MAX_AGE_SECONDS: int = 24 * 3600
    # Celery Beat schedule state file (last_run_at per entry). Its directory must be
    # writable by the agent user - provisioned in the image (see the agent Dockerfile,
    # which installs /var/celery owned by the application user). Run a single beat instance.
    SOGO_P_AGENT_BEAT_SCHEDULE_PATH: str = "/var/celery/celerybeat-schedule"

    # --- Table names ---
    SOGO_P_TABLE_SETTINGS: str             = "sogo6_sogo_settings"
    SOGO_P_TABLE_DOMAINS: str              = "sogo6_sogo_settings_domains"
    SOGO_P_TABLE_RULES: str                = "sogo6_sogo_settings_rules"
    SOGO_P_TABLE_USERS: str                = "sogo6_sogo_user_profiles"
    SOGO_P_TABLE_CALENDARS: str            = "sogo6_calendar_calendars"
    SOGO_P_TABLE_EVENTS: str               = "sogo6_calendar_events"
    SOGO_P_TABLE_REMINDERS: str            = "sogo6_calendar_reminders"
    SOGO_P_TABLE_TMP_DRAFTS: str           = "sogo6_tmp_draft"
    SOGO_P_TABLE_ADDRESSBOOKS: str         = "sogo6_contacts_addressbooks"
    SOGO_P_TABLE_CONTACTS: str             = "sogo6_contacts_contacts"
    SOGO_P_TABLE_CONTACT_LISTS: str        = "sogo6_contacts_lists"
    SOGO_P_TABLE_CONTACT_LIST_MEMBERS: str = "sogo6_contacts_list_members"
    SOGO_P_TABLE_FILE_STORAGE: str         = "sogo6_file_storage"
    SOGO_P_TABLE_ACL: str                  = "sogo6_acl"
    SOGO_P_TABLE_MAIL_KEYS: str            = "sogo6_mail_keys"

    # --- Admin Authentication ---
    SOGO_P_ADMIN: str = "admin" # Admin username
    SOGO_P_ADMIN_PWD: str = "admin" # Admin password

    def __getitem__(self, i:str) -> Any:
        if hasattr(self, i):
            return getattr(self, i)
        raise BugException(f"Try to get a process settings that does not exist: {i}")


    def get_db_settings(self) -> dict:
        """
        Return all related db settings (prefix is SOGO_P_DB)
        """
        db_dict = {
            "db_user": self.SOGO_P_DB_USER,
            "db_pwd":  self.SOGO_P_DB_PASS,
            "db_host": self.SOGO_P_DB_HOST,
            "db_port": self.SOGO_P_DB_PORT,
            "db_ssl":  self.SOGO_P_DB_SSL,
            "db_check_cert": self.SOGO_P_DB_CHECK_CERT,
            "db_ca_path": self.SOGO_P_DB_CA_PATH,
            "db_enc":  self.SOGO_P_DB_ENC,
            "db_name": self.SOGO_P_DB_NAME
        }
        return db_dict

    def get_redis_settings(self) -> dict:
        """
        Get a dict ready to be passed as kwargs to instantiate ClientRedis

        {
            "url_str": SOGO_P_REDIS_URL,
            "resp3": SOGO_P_REDIS_RESP_3
        }

        :return: Dict with the correct name and value
        :rtype: dict
        """
        redis_dict = {
            "url_str": self.SOGO_P_REDIS_URL,
            "resp3": self.SOGO_P_REDIS_RESP_3
        }
        return redis_dict

try:
    process_config = ProcessSetting() # type: ignore [call-arg]
except ValidationError as e:
    raise AggravatedException(f"Invalid Process Settings: {e}") from e