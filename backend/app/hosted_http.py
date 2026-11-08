"""Production-only bounded pre-parser buffering; local desktop API is unchanged."""
import asyncio
import tempfile

from starlette.responses import JSONResponse


class HostedBodyLimitMiddleware:
    def __init__(self, app, *, deadline_seconds=30):
        self.app, self.deadline_seconds = app, deadline_seconds

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['app'].state.settings.environment != 'production':
            return await self.app(scope, receive, send)
        settings = scope['app'].state.settings
        path = scope['path'].rstrip('/')
        limit = 64 * 1024
        if path == '/transcriptions':
            limit += settings.transcription_max_upload_bytes
        elif path in {'/reasoning/text', '/reasoning/visual'}:
            limit = settings.reasoning.max_request_bytes

        async def reject(status, message):
            await JSONResponse({'detail': message}, status_code=status)(scope, receive, send)

        headers = {key.lower(): value for key, value in scope.get('headers', [])}
        length = headers.get(b'content-length')
        if length is not None:
            if not length.isdigit():
                return await reject(400, 'Invalid request framing.')
            if int(length) > limit:
                return await reject(413, 'Request body is too large.')
        if scope['method'] == 'POST' and path == '/transcriptions':
            if not headers.get(b'content-type', b'').lower().startswith(b'multipart/form-data;'):
                return await reject(415, 'Transcription requires multipart form data.')
        with tempfile.SpooledTemporaryFile(max_size=64 * 1024, dir=settings.temp_directory) as body:
            size = 0
            try:
                async with asyncio.timeout(self.deadline_seconds):
                    while True:
                        message = await receive()
                        if message['type'] == 'http.disconnect':
                            return
                        block = message.get('body', b'')
                        size += len(block)
                        if size > limit:
                            return await reject(413, 'Request body is too large.')
                        body.write(block)
                        if not message.get('more_body', False):
                            break
            except TimeoutError:
                return await reject(408, 'Request upload timed out.')
            body.seek(0)

            async def replay():
                block = body.read(64 * 1024)
                return {'type': 'http.request', 'body': block, 'more_body': body.tell() < size}

            await self.app(scope, replay, send)
