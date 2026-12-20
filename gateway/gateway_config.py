"""Load and check toolgate.yaml."""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

# No underscores in server names. The gateway joins a server name and a tool
# name with "_", so if server names could contain "_", the server "a_b" with
# tool "c" and the server "a" with tool "b_c" would both become "a_b_c".
SERVER_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class UpstreamServer:
    name: str
    url: str


@dataclass(frozen=True)
class GatewayConfig:
    servers: list[UpstreamServer]
    list_timeout_seconds: float
    call_timeout_seconds: float


def parse_config(data: object) -> GatewayConfig:
    if not isinstance(data, dict):
        raise ConfigError("the config must be a mapping with a 'servers' list")

    raw_servers = data.get("servers")
    if not isinstance(raw_servers, list) or len(raw_servers) == 0:
        raise ConfigError("'servers' must be a non-empty list")

    servers = []
    seen_names = set()
    for index, entry in enumerate(raw_servers):
        if not isinstance(entry, dict):
            raise ConfigError(f"servers[{index}] must be a mapping with 'name' and 'url'")

        name = entry.get("name")
        url = entry.get("url")
        if not isinstance(name, str) or not SERVER_NAME_PATTERN.match(name):
            raise ConfigError(
                f"servers[{index}].name must start with a lowercase letter and use only "
                f"lowercase letters, digits and hyphens, got {name!r}"
            )
        if name in seen_names:
            raise ConfigError(f"server name {name!r} is used more than once")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ConfigError(f"servers[{index}].url must start with http:// or https://, got {url!r}")

        seen_names.add(name)
        servers.append(UpstreamServer(name=name, url=url))

    list_timeout = read_positive_number(data, "list_timeout_seconds", default=2)
    call_timeout = read_positive_number(data, "call_timeout_seconds", default=10)

    return GatewayConfig(
        servers=servers,
        list_timeout_seconds=list_timeout,
        call_timeout_seconds=call_timeout,
    )


def read_positive_number(data: dict, key: str, default: float) -> float:
    value = data.get(key, default)
    # bool is a subclass of int in Python, so rule it out on its own.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{key} must be a positive number, got {value!r}")
    return float(value)


def load_config(path: Path) -> GatewayConfig:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} is not valid YAML: {error}") from error
    return parse_config(data)
