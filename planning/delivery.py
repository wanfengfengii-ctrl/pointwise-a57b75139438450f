import http.client
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from service import BusinessError, encode_json


class PlaybackUnavailable(Exception):
    pass


class PlaybackClient:
    def __init__(self, base_url, timeout=10.0):
        parts = urlsplit(base_url)
        if (parts.scheme != 'http' or parts.hostname != '127.0.0.1' or not parts.port
                or parts.username is not None or parts.password is not None
                or parts.path not in ('', '/') or parts.query or parts.fragment):
            raise ValueError('Playback URL must be http://127.0.0.1:<port>')
        self.base_url = f'http://127.0.0.1:{parts.port}'
        self.timeout = timeout

    def _request(self, path, body=None):
        data = None if body is None else encode_json(body).encode('utf-8')
        request = Request(self.base_url + path, data=data)
        if data is not None:
            request.add_header('Content-Type', 'application/json; charset=utf-8')
        opener = build_opener(ProxyHandler({}))
        try:
            try:
                with opener.open(request, timeout=self.timeout) as response:
                    status, raw = response.status, response.read()
            except HTTPError as exc:
                with exc:
                    status, raw = exc.code, exc.read()
            message = json.loads(raw.decode('utf-8'))
        except (OSError, URLError, ValueError, http.client.HTTPException) as exc:
            raise PlaybackUnavailable('Playback reply was unavailable') from exc
        if not isinstance(message, dict) or status >= 500:
            raise PlaybackUnavailable('Playback reply could not establish an outcome')
        if not 200 <= status < 300:
            code = message.get('error')
            if not isinstance(code, str):
                raise PlaybackUnavailable('Playback rejection could not be read')
            raise BusinessError(status, code, str(message.get('message', code)))
        return message

    def send_opening(self, opening):
        return self._request('/opening', opening.to_wire())

    def send_issue(self, issue):
        return self._request('/issue', issue.to_wire())

    def send_stop(self, rehearsal_id, fade_id, stop_id):
        return self._request('/stop', {
            'rehearsal_id': rehearsal_id, 'fade_id': fade_id, 'stop_id': stop_id,
        })

    def send_pair(self, rehearsal_id, pause_id, fade_ids):
        return self._request('/pause-pair', {
            'rehearsal_id': rehearsal_id, 'pause_id': pause_id, 'fade_ids': list(fade_ids),
        })

    def find_pair(self, pause_id):
        query = urlencode({'pause_id': pause_id})
        try:
            return self._request('/pause-pair?' + query)
        except BusinessError as exc:
            if exc.code == 'PAUSE_NOT_FOUND':
                return None
            raise

    def find_stop(self, stop_id):
        query = urlencode({'stop_id': stop_id})
        try:
            return self._request('/stop?' + query)
        except BusinessError as exc:
            if exc.code == 'STOP_NOT_FOUND':
                return None
            raise
