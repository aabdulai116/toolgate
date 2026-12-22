"""Network settings shared by the Python services: where to listen, and which
Host headers to accept.

Each service copies this file into its image next to its own code.
"""

import os

from mcp.server.transport_security import TransportSecuritySettings

LOCAL_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
LOCAL_ORIGINS = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]


def listen_host() -> str:
    # 127.0.0.1 keeps a service off the network when run by hand. In a
    # container it must be 0.0.0.0, or nothing outside the container reaches it.
    return os.environ.get("HOST", "127.0.0.1")


def transport_security() -> TransportSecuritySettings:
    """Accept only requests whose Host header is a name we expect.

    This stops a web page from reaching the service through a DNS trick
    (DNS rebinding). The SDK turns the check on by itself only when the service
    listens on 127.0.0.1, and turns it off for 0.0.0.0, so we always pass it.
    Inside Docker Compose the gateway calls a server by its service name, such
    as notes:8001, so that name goes in ALLOWED_HOSTS.
    """
    hosts = list(LOCAL_HOSTS)
    extra_names = os.environ.get("ALLOWED_HOSTS", "")
    for name in extra_names.split(","):
        name = name.strip()
        if name:
            hosts.append(name + ":*")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=LOCAL_ORIGINS,
    )
