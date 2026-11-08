"""Bound raw JSON before parsing; never echo invalid private request fields."""
from fastapi.exception_handlers import request_validation_exception_handler
from starlette.responses import JSONResponse


class ReasoningBodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['path'] not in {'/reasoning/text', '/reasoning/visual'}:
            return await self.app(scope, receive, send)
        limit = scope['app'].state.settings.reasoning.max_request_bytes
        chunks, size = [], 0
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            block = message.get('body', b'')
            size += len(block)
            if size > limit:
                return await JSONResponse({'detail': 'Reasoning request is too large.'}, status_code=413)(scope, receive, send)
            chunks.append(block)
            if not message.get('more_body', False):
                break

        async def bounded_receive():
            return {'type': 'http.request', 'body': b''.join(chunks), 'more_body': False}

        await self.app(scope, bounded_receive, send)


async def safe_validation_error(request, exception):
    if request.app.state.settings.environment == 'production':
        return JSONResponse({'detail': 'Invalid request contract.'}, status_code=422)
    if request.url.path in {'/reasoning/text', '/reasoning/visual'}:
        return JSONResponse({'detail': 'Invalid reasoning request contract.'}, status_code=422)
    return await request_validation_exception_handler(request, exception)
