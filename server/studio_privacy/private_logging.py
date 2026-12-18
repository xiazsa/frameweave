"""Suppress access logs only during private requests, including static preview URLs."""
from contextvars import ContextVar
import logging

private_request=ContextVar('comfylan_private_request',default=False)

class PrivacyLogFilter(logging.Filter):
    def filter(self,record):
        return not private_request.get()

class PrivateRequestScope:
    def __init__(self,app):
        self.app=app
        logging.getLogger('uvicorn.access').addFilter(PrivacyLogFilter())

    async def __call__(self,scope,receive,send):
        if scope['type']!='http':
            return await self.app(scope,receive,send)
        cookie=dict(scope.get('headers',())).get(b'cookie',b'')
        token=private_request.set(b'comfylan_private=' in cookie or scope['path'].startswith(('/api/privacy/','/api/private/')))
        try:
            return await self.app(scope,receive,send)
        finally:
            private_request.reset(token)
