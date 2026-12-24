"""Exercise the installed iTerm2 SDK over an in-memory WebSocket."""

import asyncio
from contextlib import asynccontextmanager, redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import signal
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import iterm2
from iterm2 import api_pb2
from websockets.legacy import client

from support import IsolatedTest
from test_themes import color, profiles


class ProfileSocket:
    response_headers = {'X-iTerm2-Protocol-Version': '1.4'}

    def __init__(self):
        self.incoming = asyncio.Queue()
        self.requests = []
        self.delivered = 0
        self.closed = False
        self.receiver = None

    @asynccontextmanager
    async def connect(self, *_args, **_kwargs):
        try:
            yield self
        finally:
            self.closed = True

    async def send(self, payload):
        request = api_pb2.ClientOriginatedMessage.FromString(payload)
        response = api_pb2.ServerOriginatedMessage(id=request.id)
        if request.HasField('list_profiles_request'):
            guids = list(request.list_profiles_request.guids)
            self.requests.append(('list', guids))
            saved = response.list_profiles_response.profiles.add()
            properties = {key: color() for key in profiles.ITERM_CORE}
            properties.update(Name='Fixture', Guid='saved-guid')
            properties[profiles.SPLIT_COLORS] = False
            for key, value in properties.items():
                saved.properties.add(key=key, json_value=json.dumps(value))
        elif request.HasField('preferences_request'):
            self.requests.append(('default', []))
            result = response.preferences_response.results.add()
            result.get_default_profile_result.guid = 'saved-guid'
        else:
            raise AssertionError(f'unexpected profile request: {request}')
        self.incoming.put_nowait(response.SerializeToString())

    async def recv(self):
        self.receiver = asyncio.current_task()
        payload = await self.incoming.get()
        self.delivered += 1
        return payload


class ItermSDKAcceptance(IsolatedTest):
    def test_profile_rpc_requires_dispatch_and_closes(self):
        async def read(connection):
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(iterm2.Profile.async_get(connection), 0.05)

        legacy = ProfileSocket()
        env = {**self.env, 'ITERM2_COOKIE': 'offline-fixture',
               'DOTFILES_ITERM_ENVIRONMENT': str(self.work)}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(client, 'connect', legacy.connect), \
                patch.object(client, 'unix_connect', legacy.connect):
            asyncio.run(iterm2.Connection().async_connect(read, retry=False))
        self.assertEqual(legacy.requests, [('list', [])])
        self.assertEqual(legacy.delivered, 0)
        self.assertEqual(legacy.incoming.qsize(), 1)
        self.assertTrue(legacy.closed)

        for args, expected in ((['--list'], "'saved-guid' 'Fixture'"),
                               (['--profile', 'Fixture', '--dry-run'], 'Would apply colors')):
            socket = ProfileSocket()
            package_root = Path(iterm2.__file__).resolve().parent.parent
            handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGHUP, signal.SIGTERM)}
            try:
                with self.subTest(args=args), patch.dict(os.environ, env, clear=True), \
                        patch.object(client, 'connect', socket.connect), \
                        patch.object(client, 'unix_connect', socket.connect), \
                        patch.object(sys, 'platform', 'darwin'), \
                        patch.object(sys, 'argv', ['apply-iterm2-colors', *args]), \
                        patch.object(profiles, 'sdk_environment', return_value=package_root), \
                        patch.object(profiles.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
                        patch.object(profiles, 'prepare_iterm') as download, \
                        redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as error:
                    self.assertEqual(profiles.main(), 0, error.getvalue())
                    self.assertIn(expected, out.getvalue())
                    download.assert_not_called()
                    self.assertEqual(socket.requests, [('list', []), ('default', []), ('list', ['saved-guid'])])
                    self.assertEqual(socket.delivered, 3)
                    self.assertTrue(socket.incoming.empty())
                    self.assertTrue(socket.closed)
                    self.assertTrue(socket.receiver.done())
                    self.assertTrue(socket.receiver.get_loop().is_closed())
                    self.assertFalse(asyncio.all_tasks(socket.receiver.get_loop()))
            finally:
                for sig, handler in handlers.items():
                    signal.signal(sig, handler)


if __name__ == '__main__':
    unittest.main()
