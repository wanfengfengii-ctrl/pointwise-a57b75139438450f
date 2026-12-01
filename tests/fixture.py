import http.client
import json
from contextlib import ExitStack
from pathlib import Path
from threading import Event, Lock, Thread
from urllib.parse import urlencode, urlsplit

from planning.http import serve_control
from play.http import serve_playback
from service import JsonHandler, LocalServer


DEADLINE = 8
ROOT = Path(__file__).resolve().parents[1]


def sample_requests():
    return json.loads((ROOT / 'examples' / 'rehearsal.json').read_text(encoding='utf-8'))


def exchange(url, route, body=None, *, params=None):
    parts = urlsplit(url)
    if params:
        route += '?' + urlencode(params)
    method = 'GET' if body is None else 'POST'
    data = None if body is None else json.dumps(body).encode('utf-8')
    headers = {} if body is None else {'Content-Type': 'application/json'}
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=14)
    try:
        connection.request(method, route, body=data, headers=headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read().decode('utf-8'))
    finally:
        connection.close()


class ThreadEndpoint:
    def __init__(self, server):
        self.server = server
        self.url = server.url
        self.closed = False
        self.thread = Thread(
            target=server.serve_forever, kwargs={'poll_interval': 0.03}, daemon=True,
        )
        self.thread.start()

    def close(self):
        if not self.closed:
            self.closed = True
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(DEADLINE)
            if self.thread.is_alive():
                raise TimeoutError('HTTP endpoint did not shut down')


class TransitGate:
    def __init__(self, phase, drop):
        self.phase = phase
        self.drop = drop
        self.arrived = Event()
        self.released = Event()

    def wait(self):
        if not self.arrived.wait(DEADLINE):
            raise TimeoutError('Expected HTTP request did not reach the gate')

    def release(self):
        self.released.set()

    def pause(self):
        self.arrived.set()
        if not self.released.wait(DEADLINE + 2):
            raise TimeoutError('HTTP gate was not released')
        return self.drop


class RelayHandler(JsonHandler):
    def do_GET(self):
        self.dispatch(self._get, post=False)

    def do_POST(self):
        self.dispatch(self._post, post=True)

    def _get(self, route, query):
        return self._forward('GET', route, params=query)

    def _post(self, route, body):
        return self._forward('POST', route, body=body)

    def _forward(self, method, route, *, body=None, params=None):
        gate = self.server.relay.take(method, route)
        if gate is not None and gate.phase == 'before' and gate.pause():
            self.close_connection = True
            return None
        result = exchange(self.server.relay.target(), route, body, params=params)
        if gate is not None and gate.phase == 'after' and gate.pause():
            self.close_connection = True
            return None
        return result


class DeliveryRelay:
    def __init__(self, target):
        self.target = target
        self.lock = Lock()
        self.pending = {}
        self.gates = []
        server = LocalServer(0, RelayHandler)
        server.relay = self
        self.endpoint = ThreadEndpoint(server)
        self.url = self.endpoint.url

    def intercept(self, method, route, *, phase, drop=False):
        if phase not in ('before', 'after'):
            raise ValueError('Unknown gate phase')
        gate = TransitGate(phase, drop)
        with self.lock:
            key = (method, route)
            if key in self.pending:
                raise ValueError(f'A gate is already armed for {key}')
            self.pending[key] = gate
            self.gates.append(gate)
        return gate

    def take(self, method, route):
        with self.lock:
            return self.pending.pop((method, route), None)

    def close(self):
        for gate in self.gates:
            gate.release()
        self.endpoint.close()


def start_playback(path):
    return ThreadEndpoint(serve_playback(path))


def start_control(path, url):
    return ThreadEndpoint(serve_control(path, url))


class RehearsalRig:
    def __init__(self, directory, *, playback_factory=start_playback, control_factory=start_control):
        self.directory = Path(directory)
        self.playback_factory = playback_factory
        self.control_factory = control_factory
        self.resources = ExitStack()
        try:
            self._start_playback()
            self.relay = DeliveryRelay(lambda: self.playback.url)
            self.resources.callback(self.relay.close)
            self._start_control()
        except BaseException:
            self.resources.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return self.resources.__exit__(*exc)

    def _start_playback(self):
        self.playback = self.playback_factory(self.directory / 'playback.sqlite3')
        self.resources.callback(self.playback.close)

    def _start_control(self):
        self.control = self.control_factory(self.directory / 'control.sqlite3', self.relay.url)
        self.resources.callback(self.control.close)

    def reopen_control(self):
        self.control.close()
        self._start_control()

    def reopen_playback(self):
        self.playback.close()
        self._start_playback()

    def call(self, side, route, body=None, *, params=None, status=200):
        code, result = exchange(getattr(self, side).url, route, body, params=params)
        if code != status:
            raise AssertionError(f'{side} {route}: expected {status}, got {code}: {result}')
        return result

    def open_sample(self):
        return self.call('control', '/open', sample_requests()['config'])

    def preview(self, rehearsal_id, start, end, low, high):
        return self.call('control', '/preview', {
            'rehearsal_id': rehearsal_id, 'start_beat': start, 'end_beat': end,
            'start_level': low, 'end_level': high,
        })

    def sign(self, rehearsal_id, fade_id, start, end, low, high):
        preview = self.preview(rehearsal_id, start, end, low, high)
        return self.call('control', '/issue', issue_request(preview, fade_id))

    def sign_sample(self):
        sample = sample_requests()
        plans = []
        for fade in sample['fades']:
            preview = self.call('control', '/preview', fade['preview'])
            plans.append(self.call('control', '/issue', issue_request(preview, fade['fade_id'])))
        return plans

    def tick(self, beat, rehearsal_id='river', *, status=200):
        return self.call('playback', '/tick', {'rehearsal_id': rehearsal_id, 'beat': beat}, status=status)

    def excerpt(self, start, end, rehearsal_id='river', *, status=200):
        return self.call('playback', '/excerpt', params={
            'rehearsal_id': rehearsal_id, 'start_beat': start, 'end_beat': end,
        }, status=status)


def issue_request(preview, fade_id):
    return {
        'rehearsal_id': preview['rehearsal_id'], 'fade_id': fade_id, 'preview_id': preview['preview_id'],
    }


def q(numerator, denominator=1):
    return {'numerator': numerator, 'denominator': denominator}


def scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual, code_paths, oracle):
    evidence = {
        'case_id': case_id, 'input': inputs, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': code_paths, 'oracle': oracle,
    }
    print('POINTWISE_SCENARIO ' + json.dumps(evidence, ensure_ascii=False, separators=(',', ':')))
