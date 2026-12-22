"""Configuration for merino-py"""

from functools import partial, update_wrapper
from pathlib import Path

from dynaconf import Dynaconf, Validator

from merino.runtime import RuntimeMode

_MERINO_PACKAGE_ROOT = Path(__file__).resolve().parent.parent

# Validators for Merino settings.
_RUNTIME_MODE_VALUES = [mode.value for mode in RuntimeMode]

_validators = [
    Validator(
        "runtime.mode",
        is_type_of=str,
        is_in=_RUNTIME_MODE_VALUES,
        default="ALL",
    ),
    Validator(
        "runtime.disabled_providers",
        is_type_of=list,
    ),
    Validator(
        "runtime.skip_gcp_client_auth",
        is_type_of=bool,
        must_exist=True,
        eq=True,
        env=["production", "stage"],
    ),
    Validator("deployment.canary", is_type_of=bool),
    Validator("logging.format", is_in=["mozlog", "pretty"]),
    Validator("logging.level", is_in=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]),
    Validator("logging.can_propagate", is_type_of=bool),
    Validator("logging.log_suggest_request", is_type_of=bool),
    Validator("metrics.dev_logger", is_type_of=bool),
    Validator("metrics.host", is_type_of=str),
    Validator("metrics.port", gte=0, is_type_of=int),
    Validator("query_pattern_matching.enabled", is_type_of=bool),
    Validator("query_pattern_matching.sample_rate", gte=0, lte=1),
    Validator("query_pattern_matching.patterns", is_type_of=list),
    Validator("fleece.url_base", is_type_of=str),
    Validator("fleece.pii_path", is_type_of=str),
    Validator("fleece.search_terms_path", is_type_of=str),
    Validator("fleece.connect_timeout_sec", is_type_of=float, gt=0),
    Validator("fleece.request_timeout_sec", is_type_of=float, gt=0),
    Validator("message_handler.enabled", is_type_of=bool),
    Validator("message_handler.connect_timeout_sec", is_type_of=float, gt=0),
    Validator("message_handler.pubsub_topic", is_type_of=str),
    Validator("message_handler.max_batch_size", is_type_of=int, gt=0),
    Validator("message_handler.collection_delay_sec", is_type_of=float, gt=0),
    Validator("message_handler.shutdown_deadline_sec", is_type_of=float, gt=0),
    Validator("message_handler.max_queue_size", is_type_of=int, gt=0),
    Validator("image_gcs.gcs_project", is_type_of=str),
    Validator("image_gcs.gcs_bucket", is_type_of=str),
    Validator("image_gcs.gcs_enabled", is_type_of=bool),
    Validator("image_gcs.cdn_hostname", is_type_of=str),
    Validator("image_gcs_v2.gcs_project", is_type_of=str),
    Validator("image_gcs_v2.gcs_bucket", is_type_of=str),
    Validator("image_gcs_v2.cdn_hostname", is_type_of=str),
    Validator("accuweather.url_location_key_placeholder", is_type_of=str, must_exist=True),
    Validator(
        "accuweather.url_param_partner_code",
        is_type_of=str,
        must_exist=True,
        when=Validator("accuweather.partner_code", must_exist=True),
    ),
    Validator("accuweather.partner_code", is_type_of=str),
    Validator("amo.dynamic.api_url", is_type_of=str),
    Validator(
        "curated_recommendations.corpus_api.retry_wait_initial_seconds",
        "curated_recommendations.corpus_api.retry_wait_jitter_seconds",
        is_type_of=float,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "curated_recommendations.corpus_api.retry_count",
        "curated_recommendations.gcs.engagement.max_size",
        "curated_recommendations.gcs.engagement.cron_interval_seconds",
        "curated_recommendations.gcs.prior.max_size",
        "curated_recommendations.gcs.prior.cron_interval_seconds",
        "ml_recommendations.gcs.max_size",
        is_type_of=int,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "curated_recommendations.gcs.bucket_name",
        "curated_recommendations.gcs.gcp_project",
        "curated_recommendations.gcs.engagement.blob_name",
        "curated_recommendations.gcs.prior.blob_name",
        is_type_of=str,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "ml_recommendations.gcs.bucket_name",
        "ml_recommendations.gcs.gcp_project",
        "ml_recommendations.gcs.blob_name",
        is_type_of=str,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "interest_cohort_model.gcs.bucket_name",
        "interest_cohort_model.gcs.gcp_project",
        "interest_cohort_model.gcs.blob_name",
        is_type_of=str,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "contextual_interest.enabled",
        is_type_of=bool,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "contextual_interest.gcs.max_size",
        "contextual_interest.gcs.cron_interval_seconds",
        is_type_of=int,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "contextual_interest.gcs.bucket_name",
        "contextual_interest.gcs.gcp_project",
        "contextual_interest.gcs.blob_name",
        is_type_of=str,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "spindle.api.base_url",
        "spindle.api.api_key",
        is_type_of=str,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator(
        "spindle.api.max_wait_time_seconds",
        is_type_of=int,
        gte=0,
        lte=600,
        must_exist=True,
        env=["production", "staging", "development"],
    ),
    Validator("providers.accuweather.enabled_by_default", is_type_of=bool),
    # The Redis server URL is required when at least one provider wants to use Redis for caching.
    Validator(
        "redis.server",
        is_type_of=str,
        must_exist=True,
        when=Validator("providers.accuweather.cache", must_exist=True, eq="redis"),
    ),
    # Set the upper bound of query timeout to 5 seconds as we don't want Merino
    # to wait for responses from Accuweather indefinitely.
    Validator("providers.accuweather.query_timeout_sec", is_type_of=float, gte=0, lte=5.0),
    Validator("providers.accuweather.type", is_type_of=str, must_exist=True),
    Validator("providers.accuweather.cache", is_in=["redis", "none"]),
    Validator(
        "providers.accuweather.cache_ttls.current_condition_ttl_sec",
        is_type_of=int,
        gte=0,
    ),
    Validator("providers.accuweather.cache_ttls.forecast_ttl_sec", is_type_of=int, gte=0),
    Validator("providers.accuweather.cached_ttls.location_key_ttl_sec", is_type_of=int, gte=0),
    Validator("providers.yelp.cache_ttls.business_search_ttl_sec", is_type_of=int, gte=0),
    Validator("providers.adm.backend", is_in=["mars", "test"]),
    Validator("mars.base_url", is_type_of=str),
    Validator("providers.adm.cron_interval_sec", gt=0),
    Validator("providers.adm.enabled_by_default", is_type_of=bool),
    Validator("providers.adm.resync_interval_sec", gt=0),
    Validator("providers.adm.score", gte=0, lte=1),
    Validator("providers.adm.type", is_type_of=str, must_exist=True),
    Validator("providers.amo.backend", is_in=["dynamic", "static"]),
    Validator("providers.amo.score", gte=0, lte=1),
    Validator("providers.amo.type", is_type_of=str, must_exist=True),
    Validator("providers.amo.min_chars", is_type_of=int, gte=1, lte=10),
    Validator("providers.geolocation.enabled_by_default", is_type_of=bool),
    Validator("providers.geolocation.dummy_url", is_type_of=str),
    Validator("providers.geolocation.dummy_title", is_type_of=str),
    # comma delimited list of active sports (e.g. ["NFL","NHL","ELP"])
    Validator("providers.sports.sports", is_type_of=list),
    # base score for sport.
    Validator("providers.sports.score", is_type_of=float),
    Validator("providers.sports.enabled_by_default", is_type_of=bool),
    Validator("providers.sports.sportsdata.api_key", is_type_of=str),
    Validator("providers.sports.sportsdata.cache_dir", is_type_of=str),
    Validator("providers.sports.sportsdata.retry_max_tries", is_type_of=int, gte=1),
    Validator("providers.sports.sportsdata.retry_factor_sec", is_type_of=float, gte=0),
    Validator("providers.sports.mix_sports", is_type_of=bool, required=False),
    Validator("providers.sports.max_suggestions", is_type_of=int, gte=1, required=True),
    Validator("providers.sports.event_ttl_weeks", is_type_of=int, gte=1, required=False),
    Validator("providers.sports.intent_words", is_type_of=list),
    Validator("providers.sports_v2.enabled", is_type_of=bool),
    Validator("providers.sports_v2.leagues", is_type_of=list),
    Validator("providers.sports_v2.intent_words", is_type_of=list),
    Validator("providers.sports_v2.query_timeout_sec", is_type_of=float, gt=0),
    Validator("providers.sports_v2.circuit_breaker_failure_threshold", is_type_of=int, gte=1),
    Validator("providers.sports_v2.circuit_breaker_recover_timeout_sec", is_type_of=int, gte=1),
    Validator("providers.sports_v2.ingester.loop_interval_sec", is_type_of=int, gte=1),
    Validator(
        "providers.sports_v2.ingester.teams_and_seasons_interval_sec", is_type_of=int, gte=1
    ),
    Validator("providers.sports_v2.ingester.schedules_interval_sec", is_type_of=int, gte=1),
    Validator("providers.sports_v2.ingester.live_scores_interval_sec", is_type_of=int, gte=1),
    Validator("providers.sports_v2.es.url", is_type_of=str),
    Validator("providers.sports_v2.es.write_api_key", is_type_of=str),
    Validator("providers.sports_v2.es.index", is_type_of=str),
    # TODO: Break these out into a generic "elastic search" set?
    Validator("providers.sports.es.dsn", is_type_of=str, required=True),
    Validator("providers.sports.es.api_key", is_type_of=str, required=True),
    Validator(
        "providers.sports.es.request_timeout_sec", is_type_of=float, gte=0, lte=5.0, required=True
    ),
    Validator("providers.top_picks.enabled_by_default", is_type_of=bool),
    Validator("providers.top_picks.score", is_type_of=float, gte=0, lte=1),
    Validator("providers.top_picks.query_char_limit", is_type_of=int, gte=1),
    Validator("providers.top_picks.firefox_char_limit", is_type_of=int, gte=1),
    Validator(
        "providers.top_picks.top_picks_file_path",
        is_type_of=str,
        is_in=[
            "dev/top_picks.json",
            "apps/merino/tests/data/top_picks.json",
            "dev/top_picks_for_ci.json",
        ],
    ),
    Validator("providers.top_picks.resync_interval_sec", gt=0),
    Validator("providers.top_picks.cron_interval_sec", gt=0),
    Validator(
        "providers.top_picks.domain_data_source",
        is_type_of=str,
        is_in=["remote", "local"],
        must_exist=True,
    ),
    Validator("elasticsearch.url", is_type_of=str),
    Validator("elasticsearch.api_key", is_type_of=str),
    Validator("providers.wikipedia.backend", is_in=["elasticsearch", "test"]),
    Validator("providers.wikipedia.enabled_by_default", is_type_of=bool),
    Validator("providers.wikipedia.es_index", is_type_of=str),
    Validator("providers.wikipedia.es_max_suggestions", is_type_of=int, gte=1),
    Validator("providers.wikipedia.es_password", is_type_of=str),
    Validator(
        "providers.wikipedia.es_request_timeout_sec",
        is_type_of=float,
        gte=0,
        lte=5.0,
        required=True,
    ),
    Validator("providers.wikipedia.es_user", is_type_of=str),
    Validator("providers.wikipedia.score", gte=0, lte=1),
    Validator("providers.wikipedia.type", is_type_of=str, must_exist=True),
    # Since Firefox will time out the request to Merino if it takes longer than 200ms,
    # the default query timeout of Merino should not be greater than that 200ms.
    Validator(
        "runtime.query_timeout_sec",
        is_type_of=float,
        gte=0,
        lte=0.2,
        env=["production", "ci"],
    ),
    Validator("web.api.v1.client_variant_max", is_type_of=int, gte=0, lte=50),
    # Max set that is passed into FastAPI Query constuctor param 'max_length'.
    Validator("web.api.v1.query_character_max", is_type_of=int, gt=5, lte=500),
    Validator("web.api.v1.client_variant_character_max", is_type_of=int, gt=0, lte=100),
    # Allow a longer timeout for testing
    Validator(
        "runtime.query_timeout_sec",
        is_type_of=float,
        gte=0,
        lte=1.0,
        env=["testing"],
    ),
    # Allow a much longer timeout for development (to allow for `pdb`)
    Validator(
        "runtime.query_timeout_sec",
        is_type_of=float,
        gte=0,
        lte=600.0,
        env=["development"],
    ),
    Validator("sentry.env", is_in=["prod", "stage", "dev"]),
    Validator("sentry.mode", is_in=["disabled", "release", "debug"]),
    Validator("sentry.traces_sample_rate", gte=0, lte=1),
    Validator("manifest.resync_interval_sec", gt=0),
    Validator("manifest.cron_interval_sec", gt=0),
]

# `root_path` = The root path for Dynaconf, DO NOT CHANGE.
# `envvar_prefix` = Export envvars with `export MERINO_FOO=bar`.
# `settings_files` = Load these files in the order.
# `environments` = Enable layered environments such as `development`, `production`, `testing` etc.
# `env_switcher` = Switch environments by `export MERINO_ENV=production`. Default: `development`.
# `validators` = Define validators for Merino settings.

settings = Dynaconf(
    root_path=_MERINO_PACKAGE_ROOT,
    envvar_prefix="MERINO",
    settings_files=[
        "configs/default.toml",
        "configs/development.toml",
        "configs/production.toml",
        "configs/stage.toml",
        "configs/ci.toml",
        "configs/testing.toml",
    ],
    environments=True,
    env_switcher="MERINO_ENV",
    validators=_validators,
)


def validate_request_timeouts(value, provider_timeout_key):
    """Validate that the provider-level query timeout is greater than or equal to
    the backend-level timeout.
    """
    provider_timeout = settings.get(provider_timeout_key)
    return provider_timeout >= value


# Inter-configuration validations.
settings.validators.register(
    Validator(
        "providers.wikipedia.es_request_timeout_sec",
        condition=update_wrapper(
            partial(
                validate_request_timeouts,
                provider_timeout_key="providers.wikipedia.query_timeout_sec",
            ),
            validate_request_timeouts,
        ),
        messages={
            "condition": "Elasticsearch request timeout: {name}, must be less than or equal to the provider-level requeset timeout."
        },
    ),
    Validator(
        "providers.sports.es.request_timeout_sec",
        condition=update_wrapper(
            partial(
                validate_request_timeouts,
                provider_timeout_key="providers.sports.query_timeout_sec",
            ),
            validate_request_timeouts,
        ),
        messages={
            "condition": "Elasticsearch request timeout: {name}, must be less than or equal to the provider-level requeset timeout."
        },
    ),
)

settings.validators.validate()
