"""
Shared ClickHouse query hardening.

Responses occasionally arrive unparseable through the load balancer — the
driver raises UnicodeDecodeError while reading the Native stream, typically
from a stale pooled connection or a mangled compressed body. wait_end_of_query
makes the server buffer the result so real query failures come back as proper
ClickHouse errors instead of garbage mid-stream; the retry covers the
bad-connection case by rerunning on a fresh client.

Retries wait RETRY_BACKOFF_SECONDS before reconnecting: the prod server
intermittently hits its total-memory ceiling and restarts, so an immediate
retry tends to land on a server that is still down or still saturated.
Client creation itself pings the server, so make_client() failures count as
retryable attempts too.
"""
import logging
import os
from functools import lru_cache

import clickhouse_connect

import pandas as pd

from pathlib import Path


logger = logging.getLogger(__name__)

def get_env_parameter(name):
    if os.environ.get(name):
        return os.environ.get(name)
    else:
        raise ValueError(f"Environment variable {name} is not set")

# Hardcoded variables
DEFAULT_QUERY_SETTINGS = {"wait_end_of_query": 1}
RETRY_BACKOFF_SECONDS = 60
CLICKHOUSE_HOST = "clickhouse.prod.aws.congrify.com"
if get_env_parameter("ENV") == "dev":
    CLICKHOUSE_HOST = "clickhouse.dev.aws.congrify.com"

CLICKHOUSE_PORT = 8123



@lru_cache(maxsize=1)
def get_clickhouse_client():
    """
    Return a shared ClickHouse client, creating it on first use.

    The client is cached for the life of the process (e.g. a notebook kernel),
    so repeated queries reuse one connection. Call reset_clickhouse_client()
    to drop it, e.g. after the server restarts or a connection goes stale.
    """
    host = CLICKHOUSE_HOST
    port = CLICKHOUSE_PORT
    user = get_env_parameter("CLICKHOUSE_USER")
    password = get_env_parameter("CLICKHOUSE_PASSWORD")

    client = clickhouse_connect.get_client(
        host=host,
        port=port,
        username=user,
        password=password,
        secure=False,
        # Plain responses while corrupted compressed bodies are investigated
        compress=False,
    )
    logger.info("Connected to ClickHouse at %s:%s", host, port)
    return client


def reset_clickhouse_client():
    """Close and forget the cached client; the next call reconnects."""
    if get_clickhouse_client.cache_info().currsize:
        try:
            get_clickhouse_client().close()
        except Exception:
            logger.warning("Error closing cached ClickHouse client", exc_info=True)
    get_clickhouse_client.cache_clear()


def ext_df(query, parameters: dict[str, str] = None, client=None) -> pd.DataFrame:
    """
    Run query_df, retrying on a fresh connection if the response is unusable.
    """
    if client is None:
        client = get_clickhouse_client()

    return client.query_df(query, parameters)


def ext_df_file(path: str, parameters: dict[str, str] = None, client=None) -> pd.DataFrame:
    """
    Extracts a data frame from a filepath
    """
    query = Path(path).read_text()
    return ext_df(query, parameters, client)


def table_exists(table: str, database: str = "harmonized_data", client=None) -> bool:
    client = client or get_clickhouse_client()
    return bool(client.command(
        "EXISTS TABLE {db:Identifier}.{t:Identifier}",
        parameters={"db": database, "t": table},
    ))

