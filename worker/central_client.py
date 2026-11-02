"""Endpoint failover without blindly replaying an ambiguous write.

All endpoints MUST belong to the same database cluster and asset store.
Writes rotate the endpoint but propagate failure to the worker's durable
reconciliation loop. Only reads are retried within this client.
"""
import threading
from urllib.parse import urlsplit

import httpx


class CentralClient:
    def __init__(self, servers, token, transport=None):
        self.servers = list(dict.fromkeys(s.rstrip('/') for s in servers))
        if not self.servers:
            raise ValueError('At least one server is required')
        for server in self.servers:
            parsed = urlsplit(server)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError('Invalid server URL')
        self.index = 0
        self.lock = threading.Lock()
        self.client = httpx.Client(headers={'Authorization': 'Bearer '+token},
                                   timeout=60, trust_env=False, transport=transport)

    def request(self, method, path, **kwargs):
        attempts = len(self.servers) if method == 'GET' else 1
        for attempt in range(attempts):
            with self.lock:
                index = self.index
            try:
                response = self.client.request(method, self.servers[index]+'/'+path.lstrip('/'), **kwargs)
                if response.status_code in (502, 503, 504):
                    response.raise_for_status()
                return response
            except (httpx.TransportError, httpx.HTTPStatusError):
                with self.lock:
                    if self.index == index:
                        self.index = (index+1) % len(self.servers)
                if attempt+1 == attempts:
                    raise

    def get(self, path, **kwargs):
        return self.request('GET', path, **kwargs)

    def post(self, path, **kwargs):
        return self.request('POST', path, **kwargs)

    def close(self):
        self.client.close()
