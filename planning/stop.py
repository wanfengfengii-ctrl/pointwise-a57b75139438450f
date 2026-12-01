from planning.delivery import PlaybackUnavailable
from planning.issue import get_issued_fade
from planning.receipts import get_stop_record, record_receipt, register_stop
from service import BusinessError, transaction


def _settle(path, original, fetch):
    if original.receipt is not None and original.receipt.get('status') == 'confirmed':
        return original
    try:
        reply = fetch()
    except PlaybackUnavailable:
        reply = None
    except BusinessError as exc:
        if exc.code not in ('FADE_NOT_ADMITTED', 'REHEARSAL_NOT_OPEN'):
            raise
        reply = None
    if reply is None:
        with transaction(path) as db:
            return get_stop_record(db, original.stop_id)
    with transaction(path, write=True) as db:
        return record_receipt(db, original, reply)


def submit_stop(path, playback, rehearsal_id, fade_id, stop_id):
    with transaction(path, write=True) as db:
        previous = get_stop_record(db, stop_id)
        if previous is None and get_issued_fade(db, rehearsal_id, fade_id) is None:
            raise BusinessError(404, 'FADE_NOT_FOUND', 'No issued fade in this rehearsal')
        if previous is not None and (previous.rehearsal_id, previous.fade_id) != (rehearsal_id, fade_id):
            raise BusinessError(409, 'STOP_CONFLICT', 'Stop id is bound to a different request')
        original = register_stop(db, rehearsal_id, fade_id, stop_id)
    return _settle(path, original, lambda: playback.send_stop(rehearsal_id, fade_id, stop_id))


def query_stop(path, playback, stop_id):
    with transaction(path) as db:
        original = get_stop_record(db, stop_id)
    if original is None:
        raise BusinessError(404, 'STOP_NOT_FOUND', 'No stop with this id')
    return _settle(path, original, lambda: playback.find_stop(stop_id))
