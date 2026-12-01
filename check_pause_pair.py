import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import RemoteDisconnected
from tempfile import TemporaryDirectory

from tests.fixture import DeliveryRelay, RehearsalRig, exchange, q, sample_requests
from tests.test_processes import process_control, process_playback


SCENE = {'rehearsal_id': 'river'}
PAIR = {**SCENE, 'pause_id': 'P1', 'fade_ids': ['A', 'B']}
STOP = {**SCENE, 'stop_id': 'S1', 'fade_id': 'A'}


def prepare(rig, short=False):
    rig.call('control', '/open', {**sample_requests()['config'], 'initial_level': 0})
    a = rig.sign('river', 'A', 1, 2 if short else 5, 2, 4 if short else 10)
    b = rig.sign('river', 'B', 1, 5, 10, 2)
    return {'A': a['preview_id'], 'B': b['preview_id']}


def parts(document):
    return {item['fade_id']: item['value'] for item in document['contributions']}


def sources(document):
    return {item['fade_id']: item['source'] for item in document['contributions']}


def run_case(scenario, *args):
    with TemporaryDirectory() as directory, RehearsalRig(
        directory, playback_factory=process_playback, control_factory=process_control,
    ) as rig:
        return scenario(rig, *args)


def old_behavior(rig, substitute):
    prepare(rig)
    rig.tick(1)
    if substitute:
        for fade in ('A', 'B'):
            rig.call('control', '/stop', {**SCENE, 'stop_id': 'old-' + fade, 'fade_id': fade})
    two = rig.tick(2)
    status = 409 if substitute else 200
    receipt = rig.call('control', '/stop', STOP, status=status)
    if substitute:
        assert receipt['error'] == 'STOP_ALREADY_REGISTERED', receipt
        expected = [(4, 8), (4, 8), (4, 8)]
    else:
        assert (receipt['beat'], receipt['contribution']) == (3, q(6)), receipt
        expected = [(4, 8), (6, 6), (6, 4)]
    frames = [two, rig.tick(3), rig.tick(4)]
    assert [parts(frame) for frame in frames] == [{'A': q(a), 'B': q(b)} for a, b in expected], frames
    return {'stop_http': status, 'stop': receipt, 'frames': frames}


def drop_next_reply(relay, route):
    gate = relay.intercept('POST', route, phase='after', drop=True)
    gate.release()
    return gate


def submit_without_pause_reply(rig, hop):
    if hop:
        gate = drop_next_reply(rig.relay, hop)
        status, reply = exchange(rig.control.url, '/pause-pair', PAIR)
        gate.wait()
        assert status in (200, 202), (status, reply)
        return
    with closing(DeliveryRelay(lambda: rig.control.url)) as visitor:
        gate = drop_next_reply(visitor, '/pause-pair')
        try:
            exchange(visitor.url, '/pause-pair', PAIR)
        except RemoteDisconnected:
            gate.wait()
        else:
            raise AssertionError('Client did not lose the pause reply')


def check_stop(receipt, beat, value, pause_id):
    assert all(receipt[key] == expected for key, expected in STOP.items()), receipt
    assert (receipt['status'], receipt['beat'], receipt['contribution'], receipt.get('pause_id')) == (
        'confirmed', beat, q(value), pause_id,
    ), receipt


def check_window(frame, unrelated):
    expected = {'A': q(4), 'B': q(8), **unrelated}
    assert parts(frame) == expected, frame
    for name in ('A', 'B'):
        source = sources(frame)[name]
        assert (source['kind'], source['pause_id']) == ('pair_pause', 'P1'), frame


def recover_pair(rig, hop):
    plans = prepare(rig)
    rig.sign('river', 'C', 3, 4, 10, 12)
    first = rig.tick(1)
    old = rig.call('playback', '/close', {**SCENE, 'close_id': 'old'})
    rig.call('control', '/pause-pair', params={'pause_id': 'missing'}, status=404)
    rig.call('control', '/pause-pair', {**PAIR, 'pause_id': 'bad', 'fade_ids': ['A', 'C']}, status=409)
    submit_without_pause_reply(rig, hop)
    rig.reopen_control()
    receipt = rig.call('control', '/pause-pair', params={'pause_id': 'P1'})
    assert all(receipt[key] == expected for key, expected in PAIR.items()), receipt
    assert (receipt['status'], receipt['start_beat'], receipt['resume_beat']) == ('confirmed', 2, 4), receipt
    assert parts(receipt) == {'A': q(4), 'B': q(8)}, receipt
    assert {item['fade_id']: item['preview_id'] for item in receipt['contributions']} == plans, receipt
    policy = receipt['stop_policy']
    assert policy in ('heard', 'resume'), receipt
    rig.call('control', '/pause-pair', {**PAIR, 'fade_ids': ['A', 'C']}, status=409)
    rig.call('control', '/pause-pair', {**PAIR, 'pause_id': 'other'}, status=409)
    two = rig.tick(2)
    check_window(two, {})
    rig.call('playback', '/adjust', {**SCENE, 'level': 1})

    gate = drop_next_reply(rig.relay, '/stop')
    status, reply = exchange(rig.control.url, '/stop', STOP)
    gate.wait()
    assert status in ((200, 202) if policy == 'heard' else (202,)), (status, reply)
    rig.reopen_control()
    known = rig.call('control', '/stop', params={'stop_id': 'S1'}, status=200 if policy == 'heard' else 202)
    if policy == 'heard':
        check_stop(known, 3, 4, 'P1')
    else:
        assert (known['status'], known['pause_id'], known['effective_beat']) == ('scheduled', 'P1', 4), known
    rig.control.close()
    assert rig.control.process.poll() is not None
    rig.reopen_playback()
    three = rig.tick(3)
    check_window(three, {'C': q(10)})
    assert (three['manual_level'], three['total']) == (1, q(23)), three
    four = rig.tick(4)
    beat, value = (3, 4) if policy == 'heard' else (4, 8)
    assert parts(four) == {'A': q(value), 'B': q(4), 'C': q(12)}, four
    assert sources(four)['A']['stop_id'] == 'S1' and sources(four)['B']['kind'] == 'plan', four

    rig.reopen_control()
    stop = rig.call('control', '/stop', params={'stop_id': 'S1'})
    check_stop(stop, beat, value, 'P1')
    assert rig.call('control', '/stop', STOP) == stop
    assert rig.call('control', '/pause-pair', PAIR) == receipt
    frames = [first, two, three, four]
    assert rig.excerpt(1, 4)['frames'] == frames
    closed = rig.call('playback', '/close', {**SCENE, 'close_id': 'new'})
    assert [row['contributions'] for row in closed['timeline']] == [frame['contributions'] for frame in frames]
    assert rig.call('playback', '/read', params={'close_id': 'old'}) == old
    assert rig.call('playback', '/read', params={'close_id': 'new'}) == closed
    return {'pause': receipt, 'stop_before_resume': known, 'stop': stop, 'frames': frames}


def stop_first(rig):
    prepare(rig)
    rig.tick(1)
    check_stop(rig.call('control', '/stop', STOP), 2, 4, None)
    rig.call('control', '/pause-pair', PAIR, status=409)
    rig.tick(2)
    frame = rig.tick(3)
    assert parts(frame) == {'A': q(4), 'B': q(6)}, frame
    return frame


def stop_after_window(rig):
    prepare(rig)
    rig.tick(1)
    rig.call('control', '/pause-pair', PAIR)
    rig.tick(2)
    gate = rig.relay.intercept('POST', '/stop', phase='before')
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(rig.call, 'control', '/stop', STOP)
        try:
            gate.wait()
            check_window(rig.tick(3), {})
        finally:
            gate.release()
        receipt = pending.result()
    check_stop(receipt, 4, 8, None)
    frame = rig.tick(4)
    assert parts(frame) == {'A': q(8), 'B': q(4)}, frame
    return receipt


def short_plan(rig):
    prepare(rig, short=True)
    rig.tick(1)
    pause = rig.call('control', '/pause-pair', PAIR)
    check_window(rig.tick(2), {})
    rig.call('control', '/stop', STOP, status=200 if pause['stop_policy'] == 'heard' else 202)
    check_window(rig.tick(3), {})
    tail = rig.tick(4)
    beat, value = (3, 4) if pause['stop_policy'] == 'heard' else (4, 0)
    receipt = rig.call('control', '/stop', params={'stop_id': 'S1'})
    check_stop(receipt, beat, value, 'P1')
    assert parts(tail) == {'A': q(value), 'B': q(4)}, tail
    return receipt


def main():
    parser = argparse.ArgumentParser(description='Rehearse pair pause with the two HTTP services')
    parser.add_argument('mode', choices=('baseline', 'feature'))
    parser.add_argument('--pause-hop', help='Path of the implemented control-to-playback pause request')
    args = parser.parse_args()
    if args.mode == 'baseline':
        result = {'ordinary': run_case(old_behavior, False), 'two_ordinary_stops': run_case(old_behavior, True)}
    else:
        result = {
            'recovery': run_case(recover_pair, args.pause_hop), 'stop_first': run_case(stop_first),
            'stop_after_window': run_case(stop_after_window), 'short_plan': run_case(short_plan),
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
